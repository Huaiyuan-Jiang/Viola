"""Command line for headless mode: python -m headless <command> ...

Runs the engine in this process, or forwards every command to a running `serve` (--server URL with --token / --token-file, or
--state-file). Both go through the same route table (server.ROUTES), so a command means the same thing either way. Global flags may
come before or after the command name (for material, gen, assets, usage and plugin, put them before: everything after the folder
is handed to the plugin as it is).

Exit codes of run, ask, tell, answer and resume: 0 done, 1 error, 2 waiting for the owner, 3 quota, 4 blocked, 5 cancelled, 124 timeout
(by priority when several apply: cancelled by the owner 5 > waiting 2 > quota 3 > blocked 4 > error 1 > done 0).
Every other command: 0 when it worked, 1 when it did not (a wrong command line too), 4 when it was blocked (a folder fence, a check,
a refused hand-over: decided by the structured blocked_kind or error code, never by the words); a plugin command that ran and failed
exits with the plugin's own code."""
import argparse
import codecs
import http.client
import ipaddress
import math
import json
import os
import re
import socket
import sys
import threading
import time
from pathlib import Path
from urllib.parse import urlencode, urlsplit

from . import words as W
from .common import (GENERIC_PLUGINS, KEEP_CLAUDE_DIR_KEY, ExitCode, NotFound, VERSION, assert_owner_caller, claude_login, fenced_words, find_cut_app, mode_reason,
                     protected, read_rules_file, resolve_real_mode, same_process)

PING_SECONDS = 15   # the server's SSE heartbeat (server.PING_SECONDS)
# Words a person reads on the command line (help, and what a command that may start models says first on stderr). Written from a
# description of what each line must say (docs/headless.md); kept together so they are changed in one place.
SAY = dict(
    help_fake='用模拟模式试流程，不调真实 AI，照预设脚本运行，不花额度',
    help_real='明确用真实 AI，不写 --fake 时默认就是，测试或自查环境里写它会被拒',
    help_doctor='开工前查一遍环境：用真实还是模拟 AI、导出工具在哪、Claude 用哪份登录和能不能用',
    # mcp-try 那几句给用户看，原样照用
    help_mcp_try='试一次还没试通的外部工具，首次会先下载，最多等 5 分钟，试通后 AI 才能用。后面加上工具名，可以只试那几个。',
    mcp_untried='外部工具 {names} 还没试通，AI 现在用不到。可以运行 python -B -m headless mcp-try 试一次。',
    mcp_tried='{name} 已试通，AI 现在能用了。',
    mcp_failed='{name} 没试通，AI 暂时用不到。{why}',
    mcp_none='当前没有需要试通的外部工具，什么也没做。',
    help_keep_claude_dir='在别的 Claude 会话里运行时继续用那个会话的登录文件夹，默认用平时打开软件的那份',
    help_plugin_timeout='最多等多少秒，导出成片（cut export、cut wait）和做动画（anim）默认 3600 秒，其他插件默认 120 秒',
    help_timeout='最多等多少秒，默认 21600 秒即 6 小时，写 0 等到做完。本机运行时超时、Ctrl+C 或关终端会停掉任务；连 serve 时超时只退出命令，任务继续',
    help_resume='接着做上次中途停下的任务，比如额度用完、超时、被停或连接断开，已经做好的不重做',
    help_run_resume='接着做上次中途停下的任务，已经做好的不重做，可附一句给 AI 的话，不写就用默认的',
    mode_real='这次用真实 AI 成员，会花你的 AI 额度。',
    mode_real_env='这次用真实 AI 成员，会花你的 AI 额度，由环境变量 CREATOR_BASES=real 指定。',
    mode_fake_flag='这次用模拟模式，命令里带了 --fake。不调真实 AI，只照预设脚本走流程，不花额度，去掉 --fake 就会改用真实 AI。',
    mode_fake_env='这次用模拟模式，环境变量 CREATOR_BASES 设成了 fake。不调真实 AI，只照预设脚本走流程，不花额度，删掉这个环境变量或加 --real 就会改用真实 AI。',
    mode_fake_protected='这次用模拟模式，当前是测试或自查环境，设了 CREATOR_FAKE_ONLY 或 CREATOR_SMOKE。不调真实 AI，不花额度，这里只能模拟运行，加 --real 也会被拒。',
    export_found='导出工具已找到，这次可以导出成片，位置在 {program}。',
    export_env='导出工具已找到，这次可以导出成片，用的是环境变量 CREATOR_CUT_APP 指定的 {program}。',
    export_ignored='环境变量 CREATOR_CUT_APP 指定的导出工具不存在或路径写法不对，这次没用它，已改用软件自己找到的。',
    export_missing='找不到导出工具，缺少 {missing}。AI 还能剪时间线，但出不了成片，已告诉 AI 别另找办法拼成片。如果从源代码文件夹启动，进里面的 shell 文件夹运行 npm install；如果是装好的软件，说明安装包不完整，重新解压一份。',
    login_ok='Claude 登录可用，文件夹在 {dir}，有效期到 {until}。',
    login_ok_no_date='Claude 登录可用，文件夹在 {dir}，查不到到期时间。',
    login_expired='Claude 登录已过期，文件夹在 {dir}。默认团队会改用别家 AI，指定 Claude 的成员开不了工，在终端运行 claude auth login 重新登录。',
    login_missing='Claude 未登录，文件夹 {dir} 里没有登录信息。默认团队会改用别家 AI，指定 Claude 的成员开不了工，在终端运行 claude auth login 登录。',
    login_unknown='Claude 登录文件看不出能不能用，文件夹在 {dir}。这次照常开工，如果不能用，Claude 成员会报错。',
    login_token_env='Claude 登录由环境变量 CLAUDE_CODE_OAUTH_TOKEN 决定，不看电脑上的登录文件夹。',
    login_dropped='当前终端带着另一个 Claude 会话的登录文件夹 {dropped}，这次没用它，改用平时打开软件的那一份。要用那个会话的登录，在命令里加 --keep-claude-config-dir。',
    login_session='这次用的是当前 Claude 会话的登录，和平时打开软件用的不一定是同一份，额度和设置可能不一样。',
)
GLOBAL_FLAGS = (('--json', dict(action='store_true', help='结果输出成 JSON')),
                ('--jsonl', dict(action='store_true', help='run、ask、events：一行一个事件，最后一行是结果')),
                ('--quiet', dict(action='store_true', help='成功时不输出')),
                ('--fake', dict(action='store_true', help=SAY['help_fake'])),
                ('--real', dict(action='store_true', help=SAY['help_real'])),
                ('--user-dir', dict(help='用户自己的文件夹（默认和软件一样）')),
                ('--server', dict(help='转给已经在跑的 serve，例如 http://127.0.0.1:端口')),
                ('--token', dict(help='serve 的口令')),
                ('--token-file', dict(help='从文件读口令')),
                ('--state-file', dict(help='serve：写下地址和口令的文件；其他命令：从这个文件读地址和口令（口令只发给这个文件里的地址）')),
                ('--allow-insecure-remote', dict(action='store_true', help='允许用明文 HTTP 把口令发给不是本机的 --server')),
                ('--telemetry', dict(choices=('on', 'off', 'on-with-id'), help='没有窗口、由别的 AI 或命令行来用小薇时，统计也默认开着。在窗口的「设置」里关掉会跟着关，命令里加 --telemetry off 这一次就不发。')),
                ('--keep-claude-config-dir', dict(action='store_true', help=SAY['help_keep_claude_dir'])))
WAITING = ('run', 'ask', 'tell', 'answer', 'resume')
STARTS_WORK = WAITING + ('serve', 'batch')   # the commands that may start models: they say first which bases, export program and login they use
PLUGIN_TIMEOUT = 120    # seconds a plugin command may take
WAIT_DEFAULT, WAIT_MAX = 21600, 2_000_000   # run, ask, tell, answer, resume: how long they follow the work (unattended.WAIT_DEFAULT); 0: no limit
CUT_TIMEOUT = 3600      # cut export and cut wait: an export takes about as long as the cut runs; anim: a render is waited for to its end
PLUGIN_COMMANDS = ('material', 'gen', 'assets', 'usage', 'plugin')
SEND_FAILED = ('blocked', 'crashed', 'unconfirmed', 'failed')
BLOCKED_CODES = ('fence', 'checks', 'send')   # server error codes that mean "blocked" (exit 4)


class RemoteError(Exception):
    def __init__(self, code, message, kind=None):
        super().__init__(message)
        self.code = code
        self.kind = kind


class Parser(argparse.ArgumentParser):
    """argparse whose command-line errors exit with 1 (2 means a question waits for the owner)."""

    def error(self, message):
        self.print_usage(sys.stderr)
        self.exit(int(ExitCode.ERROR), f'{self.prog}: error: {message}\n')


def build_parser():
    common = Parser(add_help=False)
    for flag, more in GLOBAL_FLAGS:
        common.add_argument(flag, default=argparse.SUPPRESS, **more)
    parser = Parser(prog='python -m headless', description=__doc__, formatter_class=argparse.RawDescriptionHelpFormatter, parents=[common])
    parser.add_argument('--version', action='version', version=VERSION)
    sub = parser.add_subparsers(dest='command', required=True)

    def add(name, help_text=None):
        return sub.add_parser(name, parents=[common], help=help_text)

    s = add('serve', '起本机 HTTP + SSE 服务')
    s.add_argument('--host', default='127.0.0.1')
    s.add_argument('--port', type=port_number, default=0)
    s.add_argument('--allow-non-loopback', action='store_true')
    s.add_argument('--public-host', help='监听 0.0.0.0 或 :: 时必写：别人访问这台机器用的地址')

    r = add('run', '无人值守地跑一件事，直到结束')
    r.add_argument('folder')
    r.add_argument('prompt', nargs='?')
    r.add_argument('--prompt-file')
    r.add_argument('--to', default='viola')
    r.add_argument('--card')
    r.add_argument('--interactive', '--raw-prompt', dest='raw', action='store_true', help='不加无人值守说明，原话交出去')
    r.add_argument('--auto-approve-checks', action='store_true')
    r.add_argument('--answer', nargs=2, metavar=('QUESTION_ID', 'REPLY'))
    r.add_argument('--resume', action='store_true', help=SAY['help_run_resume'])
    r.add_argument('--timeout', type=wait_seconds, default=WAIT_DEFAULT, help=SAY['help_timeout'])
    r.add_argument('--cancel-on-timeout', action='store_true')
    r.add_argument('--persist', type=int, default=3, help='连接断了、AI 没回话、一件活到了时间上限、额度一小时内恢复时，软件自己接着做，最多这么多次（0：不自己接）')
    r.add_argument('--watch', action='store_true', help='定时回来看一眼用：只接软件或连接停下的活，你自己停的不接；没有要接的就退出 0')
    r.add_argument('--fallback', action='append', default=[], metavar='底座:模型', help='同一个 AI 接着做也没用时（额度要等很久、登录失效、一直出错），把Viola换成这一个再接着做；可以写好几个，一个一个换')
    r.add_argument('--no-auto-fallback', action='store_true', help='不自己换 AI：默认在同一个 AI 接着做也没用时，软件从这台电脑上能用的 AI 里挑一个换上（顺序和花钱的限制看用户文件夹里的 备选AI.json）')
    r.add_argument('--no-install', action='store_true', help='不自己装本机转写：默认素材里有声音、这台电脑又没有任何转写时，开跑前先装上（约 240 MB），装不上也接着跑')
    r.add_argument('--no-watchdog', action='store_true', help='不带看门的小进程：默认 run 起活时带一个，run 自己没了而活没做完，它会照 --resume --watch 接上')
    r.add_argument('--persist-wait', type=float, default=3600, help='额度还有多少秒内恢复就等它（默认 3600）')
    r.add_argument('--rules', help='把这个文件写成项目的 .creator/规矩.md（每位成员开工都会看到；最多 20 KB）')

    b = add('batch', '一次做好几件：清单文件里每行「项目文件夹 | 一句话」，或同一个项目里的几句话依次做，一件一件做，最后给一张表')
    b.add_argument('list', nargs='?', help='清单文件：每行「项目文件夹 | 要做的一句话」，# 开头的行不算')
    b.add_argument('--folder', help='同一个项目里依次做（配 --prompts）')
    b.add_argument('--prompts', help='一个文件，每行一句话，在 --folder 这个项目里依次做')
    b.add_argument('--interactive', '--raw-prompt', dest='raw', action='store_true', help='不加无人值守说明，原话交出去')
    b.add_argument('--auto-approve-checks', action='store_true')
    b.add_argument('--timeout', type=wait_seconds, default=WAIT_DEFAULT, help='每一件最多等多久（秒，0 一直等）')
    b.add_argument('--persist', type=int, default=3, help='每一件在连接断、没回话、到时限、额度一小时内恢复时自己接着做，最多这么多次')
    b.add_argument('--persist-wait', type=float, default=3600)
    b.add_argument('--fallback', action='append', default=[], metavar='底座:模型')
    b.add_argument('--no-auto-fallback', action='store_true')
    b.add_argument('--no-install', action='store_true')

    e = add('events', '跟着看事件')
    e.add_argument('folder', nargs='?')
    e.add_argument('--timeout', type=float, default=0, help='看这么多秒后停（0：一直看到 Ctrl+C）')

    p = add('project').add_subparsers(dest='op', required=True)
    i = p.add_parser('init', parents=[common])
    i.add_argument('folder')
    for flag in ('--name', '--base', '--model', '--team', '--plugins', '--title', '--trade', '--rules'):
        i.add_argument(flag)
    p.add_parser('open', parents=[common]).add_argument('folder')
    c = p.add_parser('close', parents=[common])
    c.add_argument('folder')
    c.add_argument('--stop-jobs', action='store_true')
    rn = p.add_parser('rename', parents=[common])
    rn.add_argument('folder')
    rn.add_argument('name')
    p.add_parser('list', parents=[common])

    st = add('seat').add_subparsers(dest='op', required=True)
    sa = st.add_parser('add', parents=[common])
    sa.add_argument('folder')
    for flag in ('--base', '--model', '--title', '--trade', '--about'):
        sa.add_argument(flag)
    sa.add_argument('--read-only', dest='read_only', action='store_true', default=None, help='设成只读。Antigravity 真的只能看项目文件，别家改了才被停下')
    sa.add_argument('--writable', dest='read_only', action='store_false', help='可以改（默认）')
    ss = st.add_parser('set', parents=[common])
    ss.add_argument('folder')
    ss.add_argument('seat')
    for flag in ('--base', '--model', '--title', '--trade', '--about'):
        ss.add_argument(flag)
    ss.add_argument('--read-only', dest='read_only', action='store_true', default=None, help='设成只读。Antigravity 真的只能看项目文件，别家改了才被停下')
    ss.add_argument('--writable', dest='read_only', action='store_false', help='改成可以改')
    ss.add_argument('--stop', action='store_true')
    sr = st.add_parser('remove', parents=[common])
    sr.add_argument('folder')
    sr.add_argument('seat')
    sr.add_argument('--stop', action='store_true')

    pr = add('preset').add_subparsers(dest='op', required=True)
    pr.add_parser('list', parents=[common])
    pa = pr.add_parser('apply', parents=[common])
    pa.add_argument('folder')
    pa.add_argument('role')
    pa.add_argument('--base')
    pa.add_argument('--model')

    for name in ('ask', 'tell'):
        a = add(name)
        a.add_argument('folder')
        a.add_argument('text')
        a.add_argument('--to', default='viola')
        a.add_argument('--no-wait', action='store_true', help='只交出去不等（只能配 --server/--state-file）')
        a.add_argument('--timeout', type=wait_seconds, default=WAIT_DEFAULT, help=SAY['help_timeout'])
        if name == 'ask':
            a.add_argument('--card')
    an = add('answer')
    an.add_argument('folder')
    an.add_argument('question', type=int)
    an.add_argument('text')
    an.add_argument('--to')
    an.add_argument('--no-wait', action='store_true')
    an.add_argument('--timeout', type=wait_seconds, default=WAIT_DEFAULT, help=SAY['help_timeout'])
    cn = add('cancel')
    cn.add_argument('folder')
    cn.add_argument('seat', nargs='?', default='')
    cn.add_argument('--by', choices=('owner', 'desk'), default='owner')
    rs = add('resume', SAY['help_resume'])
    rs.add_argument('folder')
    rs.add_argument('--to', default='viola')
    rs.add_argument('--no-wait', action='store_true')
    rs.add_argument('--timeout', type=wait_seconds, default=WAIT_DEFAULT, help=SAY['help_timeout'])
    w = add('waive')
    w.add_argument('folder')
    w.add_argument('name')
    w.add_argument('reason', nargs='?', default='')

    for name in ('state', 'snapshot', 'goal'):
        add(name).add_argument('folder')
    t = add('timeline')
    t.add_argument('folder')
    t.add_argument('--after')
    f = add('files')
    f.add_argument('folder')
    f.add_argument('rel', nargs='?', default='')
    f.add_argument('--offset', type=int, default=0)
    f.add_argument('--limit', type=int, default=1000)
    fd = add('find')
    fd.add_argument('folder')
    fd.add_argument('query', nargs='?', default='')
    fd.add_argument('--limit', type=int, default=40)
    ln = add('lineage')
    ln.add_argument('folder')
    ln.add_argument('rel')
    add('recents').add_argument('folders', nargs='+')

    ch = add('checks').add_subparsers(dest='op', required=True)
    ch.add_parser('list', parents=[common]).add_argument('folder')
    tg = ch.add_parser('toggle', parents=[common])
    tg.add_argument('folder')
    tg.add_argument('template')
    tg.add_argument('state', choices=('on', 'off'))
    dr = ch.add_parser('draft', parents=[common])
    dr.add_argument('folder')
    dr.add_argument('title')
    dr.add_argument('rule')
    ap = ch.add_parser('approve', parents=[common])
    ap.add_argument('folder')
    ap.add_argument('--version', required=True, help='checks list 给的 approval_version：你核对过的那一版')

    pf = add('profile').add_subparsers(dest='op', required=True)
    pf.add_parser('list', parents=[common])
    for op in ('approve', 'reject'):
        pf.add_parser(op, parents=[common]).add_argument('item', type=int)

    df = add('defaults').add_subparsers(dest='op', required=True)
    df.add_parser('show', parents=[common])
    df.add_parser('set', parents=[common]).add_argument('file')
    df.add_parser('reset', parents=[common])
    add('bases').add_argument('--fresh', action='store_true')
    add('caps')
    tm = add('transcribe-mode')
    tm.add_argument('folder')
    tm.add_argument('mode', nargs='?', choices=('timed', 'text'))

    m = add('material')
    m.add_argument('--mode', choices=('timed', 'text'))
    m.add_argument('--timeout', type=int, default=180)
    m.add_argument('folder')
    m.add_argument('args', nargs=argparse.REMAINDER)
    g = add('gen')
    g.add_argument('--execute', action='store_true', help='submit 登记以后，用 gen 自己的等待脚本提交并等结果')
    g.add_argument('--wait-timeout', type=int, default=180)
    g.add_argument('folder')
    g.add_argument('args', nargs=argparse.REMAINDER)
    asx = add('assets')
    asx.add_argument('folder')
    asx.add_argument('args', nargs=argparse.REMAINDER)
    u = add('usage')
    u.add_argument('args', nargs=argparse.REMAINDER)
    pl = add('plugin')
    pl.add_argument('--timeout', type=int, default=0, help=SAY['help_plugin_timeout'])
    pl.add_argument('name', choices=GENERIC_PLUGINS)
    pl.add_argument('folder')
    pl.add_argument('args', nargs=argparse.REMAINDER)

    add('doctor', SAY['help_doctor']).add_argument('--no-logins', action='store_true', help='不查「登录和额度」那一节（它要看各家 AI 的状态，慢几秒）')
    add('mcp-try', SAY['help_mcp_try']).add_argument('names', nargs='*', metavar='名字')

    sd = add('shutdown', '关掉 serve')
    sd.add_argument('--keep-jobs', action='store_true', help='不停正在做的活（它们会随服务进程一起结束）')
    return parser


def wait_seconds(text):
    """--timeout of a waiting command: seconds from 0 (no limit) to WAIT_MAX, finite."""
    try:
        value = float(text)
    except ValueError:
        value = -1
    if not 0 <= value <= WAIT_MAX:   # also refuses nan and inf
        raise argparse.ArgumentTypeError(f'--timeout 的值不对。请改成 0 到 {WAIT_MAX} 之间的数字，单位是秒。写 0 会一直等到做完。')   # shown to the user word for word
    return value


def port_number(text):
    """--port of serve: 0 (any free port) to 65535. Past it the socket refused with OverflowError, said as "type the same command again"."""
    try:
        value = int(text)
    except ValueError:
        raise argparse.ArgumentTypeError('要写端口号') from None
    if not 0 <= value <= 65535:
        raise argparse.ArgumentTypeError('要写 0 到 65535 之间的端口号（0 表示随便找一个空着的）')
    return value


def flag(args, name, default=None):
    return getattr(args, name, default)


def _abs(path, local=True):
    """A folder or file named on the command line as the engine gets it. Locally (or for a server on this machine): absolute, but
    with links left in place, so the engine itself refuses a linked folder. For a server elsewhere: exactly as written."""
    if not local:
        return str(path)
    return os.path.abspath(os.path.expanduser(str(path)))


def _json_file(path, what):
    try:
        return json.loads(Path(path).read_text(encoding='utf-8-sig'))
    except (OSError, ValueError):
        raise ValueError(f'{what}读不出来。') from None


def text_file(path, what):
    """The text of a file named on the command line: UTF-8 (with or without a BOM), or UTF-16 with its BOM (what Windows PowerShell 5's
    `>` writes). Anything else is said as the software's own sentence, not Python's English about a codec."""
    return decode_text(Path(path).read_bytes(), what)


def decode_text(data, what):
    try:
        return data.decode('utf-16') if data[:2] in (codecs.BOM_UTF16_LE, codecs.BOM_UTF16_BE) else data.decode('utf-8-sig')
    except UnicodeDecodeError:
        raise ValueError(f'{what}要是 UTF-8 文字。') from None


def prompt_of(args):
    if args.prompt_file:
        return text_file(args.prompt_file, '--prompt-file 的文件')
    if args.prompt == '-':   # the bytes, not sys.stdin's text: a pipe is decoded with the locale's code page (cp1252, cp936), UTF-8 comes out garbled
        return decode_text(sys.stdin.buffer.read(), '从标准输入传进来的文字')
    return args.prompt


def request_of(args, local=True):
    """(method, path, params) for a command: the same for the local engine and a server (local: paths are this machine's)."""
    c, op = args.command, flag(args, 'op')
    F = _abs(args.folder, local) if getattr(args, 'folder', None) else None
    if c == 'run':
        answer = dict(id=int(args.answer[0]), text=args.answer[1]) if args.answer else None
        body = dict(folder=F, to=args.to, unattended=not args.raw, auto_approve_checks=args.auto_approve_checks, timeout=args.timeout,
                    cancel_on_timeout=args.cancel_on_timeout, resume=args.resume, persist=args.persist, persist_wait=args.persist_wait, watch=args.watch, auto_fallback=not args.no_auto_fallback, fallback=[dict(base=b, model=m) for b, m in fallbacks_of(args)])
        if answer:
            body['answer_question'] = answer
        elif not args.resume or args.prompt is not None or args.prompt_file:
            body['prompt'] = prompt_of(args)   # with --resume: what Viola is told instead of the default words
        if args.card:
            body['card'] = _json_file(args.card, '任务卡')
        if args.rules:
            body['rules'] = read_rules_file(args.rules)   # read here, on the machine the file is on, never followed through a link
        return 'POST', '/v1/projects/run', body
    if c in ('ask', 'tell', 'answer', 'resume'):
        if args.no_wait:
            if c == 'ask':
                return 'POST', '/v1/projects/ask', dict(folder=F, text=args.text, to=args.to, card=_json_file(args.card, '任务卡') if args.card else None)
            if c == 'tell':
                return 'POST', '/v1/projects/tell', dict(folder=F, text=args.text, to=args.to)
            if c == 'answer':
                return 'POST', '/v1/projects/answer', dict(folder=F, question=args.question, text=args.text, to=args.to)
            return 'POST', '/v1/projects/resume', dict(folder=F, to=args.to)
        body = dict(folder=F, unattended=False, timeout=args.timeout)
        if c == 'ask':
            body.update(prompt=args.text, to=args.to, card=_json_file(args.card, '任务卡') if args.card else None)
        elif c == 'tell':
            body.update(prompt=args.text, to=args.to, tell_only=True)
        elif c == 'answer':
            body.update(answer_question=dict(id=args.question, text=args.text, to=args.to))
        else:
            body.update(resume=True, to=args.to)
        return 'POST', '/v1/projects/run', body
    simple = {
        'cancel': lambda: ('POST', '/v1/projects/cancel', dict(folder=F, seat=args.seat, by=args.by)),
        'waive': lambda: ('POST', '/v1/projects/waive', dict(folder=F, name=args.name, reason=args.reason)),
        'state': lambda: ('GET', '/v1/projects/state', dict(folder=F)),
        'snapshot': lambda: ('POST', '/v1/projects/snapshot', dict(folder=F)),
        'goal': lambda: ('GET', '/v1/projects/goal', dict(folder=F)),
        'timeline': lambda: ('GET', '/v1/projects/timeline', dict(folder=F, **({'after': args.after} if args.after else {}))),
        'files': lambda: ('GET', '/v1/projects/files', dict(folder=F, rel=args.rel, offset=args.offset, limit=args.limit)),
        'find': lambda: ('GET', '/v1/projects/find', dict(folder=F, query=args.query, limit=args.limit)),
        'lineage': lambda: ('GET', '/v1/projects/lineage', dict(folder=F, rel=args.rel)),
        'recents': lambda: ('POST', '/v1/projects/recents', dict(folders=[_abs(x, local) for x in args.folders])),
        'bases': lambda: ('GET', '/v1/bases', dict(fresh='1' if args.fresh else '0')),
        'caps': lambda: ('GET', '/v1/caps', {}),
        'transcribe-mode': lambda: ('POST', '/v1/transcribe-mode', dict(folder=F, mode=args.mode)) if args.mode else ('GET', '/v1/transcribe-mode', dict(folder=F)),
        'material': lambda: ('POST', '/v1/plugins/material', dict(folder=F, args=args.args, mode=args.mode, timeout=args.timeout)),
        'gen': lambda: ('POST', '/v1/plugins/gen', dict(folder=F, args=args.args, execute=args.execute, wait_timeout=args.wait_timeout)),
        'assets': lambda: ('POST', '/v1/plugins/assets', dict(folder=F, args=args.args)),
        'usage': lambda: ('POST', '/v1/plugins/usage', dict(args=args.args)),
        'plugin': lambda: ('POST', '/v1/plugins/run', dict(plugin=args.name, folder=F, args=args.args, timeout=plugin_timeout(args))),
        'shutdown': lambda: ('POST', '/v1/shutdown', dict(stop_jobs=not args.keep_jobs)),
    }
    if c in simple:
        return simple[c]()
    grouped = {
        ('project', 'init'): lambda: ('POST', '/v1/projects/init', dict(folder=F, name=args.name, base=args.base, model=args.model,
                                                                       team_file=_abs(args.team, local) if args.team else None, title=args.title, trade=args.trade,
                                                                       plugins=[x for x in args.plugins.split(',') if x] if args.plugins else None,
                                                                       rules=read_rules_file(args.rules) if args.rules else None)),
        ('project', 'open'): lambda: ('POST', '/v1/projects/open', dict(folder=F)),
        ('project', 'close'): lambda: ('POST', '/v1/projects/close', dict(folder=F, stop_jobs=args.stop_jobs)),
        ('project', 'rename'): lambda: ('POST', '/v1/projects/rename', dict(folder=F, name=args.name)),
        ('project', 'list'): lambda: ('GET', '/v1/projects', {}),
        ('seat', 'add'): lambda: ('POST', '/v1/seats/add', dict(folder=F, base=args.base, model=args.model, title=args.title, trade=args.trade, about=args.about, **ro_of(args))),
        ('seat', 'set'): lambda: ('POST', '/v1/seats/set', dict(folder=F, seat=args.seat, base=args.base, model=args.model, title=args.title, trade=args.trade, about=args.about, stop=args.stop, **ro_of(args))),
        ('seat', 'remove'): lambda: ('POST', '/v1/seats/remove', dict(folder=F, seat=args.seat, stop=args.stop)),
        ('preset', 'list'): lambda: ('GET', '/v1/presets', {}),
        ('preset', 'apply'): lambda: ('POST', '/v1/presets/apply', dict(folder=F, role_id=args.role, base=args.base, model=args.model)),
        ('checks', 'list'): lambda: ('GET', '/v1/checks', dict(folder=F)),
        ('checks', 'toggle'): lambda: ('POST', '/v1/checks/toggle', dict(folder=F, template_id=args.template, enabled=args.state == 'on')),
        ('checks', 'draft'): lambda: ('POST', '/v1/checks/draft', dict(folder=F, title=args.title, rule=args.rule)),
        ('checks', 'approve'): lambda: ('POST', '/v1/checks/approve', dict(folder=F, version=args.version)),
        ('profile', 'list'): lambda: ('GET', '/v1/profile', {}),
        ('profile', 'approve'): lambda: ('POST', '/v1/profile/approve', dict(item_id=args.item)),
        ('profile', 'reject'): lambda: ('POST', '/v1/profile/reject', dict(item_id=args.item)),
        ('defaults', 'show'): lambda: ('GET', '/v1/defaults', {}),
        ('defaults', 'set'): lambda: ('POST', '/v1/defaults', dict(data=_json_file(args.file, '默认一组的文件'))),
        ('defaults', 'reset'): lambda: ('POST', '/v1/defaults/reset', {}),
    }
    return grouped[(c, op)]()


class Remote:
    def __init__(self, base_url, token, expected_mode=None, allow_insecure=False):
        parts = urlsplit(base_url)
        try:
            port = parts.port
        except ValueError:
            port = None
        if parts.scheme != 'http' or not parts.hostname or not port:
            raise ValueError('--server 要写成 http://127.0.0.1:端口。')
        if not host_is_loopback(parts.hostname) and not allow_insecure:
            raise ValueError('--server 不是本机地址：口令会用明文 HTTP 发出去。确实要这样做请加 --allow-insecure-remote。')
        self.host, self.port, self.token, self.expected_mode = parts.hostname, port, token, expected_mode
        self.local, self.unseen = host_is_loopback(parts.hostname), False

    def _conn(self, timeout):
        return http.client.HTTPConnection(self.host, self.port, timeout=timeout)

    def _headers(self, more=None):
        headers = {'Authorization': 'Bearer ' + self.token}
        if self.unseen:   # --quiet：回话不印出来，统计的说明先别算说过（headless/server.py）
            headers['X-Creator-Unseen'] = '1'
        if self.expected_mode:
            headers['X-Creator-Expected-Mode'] = self.expected_mode
        if not users_own():
            headers['X-Creator-Not-User'] = '1'   # the service may be the user's own: only this end knows who types (headless/server.py)
        headers.update(more or {})
        return headers

    def call(self, method, path, params, timeout=None):
        params = {k: v for k, v in (params or {}).items() if v is not None}
        headers = self._headers()
        body = None
        if method == 'GET':
            path = path + ('?' + urlencode(params) if params else '')
        else:
            body = json.dumps(params, ensure_ascii=False).encode('utf-8')
            headers['Content-Type'] = 'application/json'
        conn = self._conn(None if timeout == 0 else timeout or 3600)   # 0: a run with no limit, the answer comes when the work is done
        try:
            conn.request(method, path, body=body, headers=headers)
            response = conn.getresponse()
            data = response.read()
        finally:
            conn.close()
        try:
            value = json.loads(data.decode('utf-8'))
        except ValueError:
            value = dict(ok=False, error=data.decode('utf-8', 'replace')[:300])
        if response.status != 200:
            raise RemoteError(response.status, value.get('error') if isinstance(value, dict) else str(value),
                              value.get('code') if isinstance(value, dict) else None)
        return value

    def events(self, folder, on_item, stop, timeout=0, ready=None, failed=None):
        """Read the SSE stream until `stop` is set, `timeout` seconds pass (0: never) or the server closes it. The deadline and `stop`
        apply from the first moment: a watcher thread starts before connecting and cuts the socket (the connection itself is given
        only the time left), so a server that never answers the request cannot hold this past the deadline. `ready` is set once the
        server has said it is connected; `failed` (when given) is set instead when subscribing did not work, so a waiter can tell
        the two apart. Every frame keeps its SSE event type (overflow among them)."""
        end = time.monotonic() + timeout if timeout else None
        done, held = threading.Event(), {}

        def cut():
            sock = held.get('sock')
            try:
                sock is not None and sock.shutdown(socket.SHUT_RDWR)
            except (OSError, AttributeError):
                pass

        def watch():
            while not done.is_set() and not stop.is_set() and (end is None or time.monotonic() < end):
                done.wait(0.1)
            if not done.is_set():
                held['cut'] = True
                cut()
        watcher = threading.Thread(target=watch, name='headless-sse-watch', daemon=True)
        watcher.start()
        conn, response = None, None
        try:
            left = (end - time.monotonic()) if end else PING_SECONDS * 2 + 10
            if left <= 0 or stop.is_set():
                raise TimeoutError('还没连上就到时间了。')
            conn = self._conn(min(left, PING_SECONDS * 2 + 10))
            conn.sock = held['sock'] = socket.create_connection((self.host, self.port), timeout=min(left, PING_SECONDS * 2 + 10))
            if held.get('cut'):
                raise TimeoutError('还没连上就到时间了。')
            path = '/v1/events' + ('?' + urlencode(dict(folder=folder)) if folder else '')
            conn.request('GET', path, headers=self._headers({'Accept': 'text/event-stream'}))
            response = conn.getresponse()
            if response.status != 200:
                data = response.read()
                try:
                    value = json.loads(data.decode('utf-8'))
                except ValueError:
                    value = {}
                raise RemoteError(response.status, (value.get('error') if isinstance(value, dict) else None) or data.decode('utf-8', 'replace')[:300],
                                  value.get('code') if isinstance(value, dict) else None)
            held['sock'].settimeout(PING_SECONDS * 2 + 10)   # longer than two heartbeats: silence beyond that is a dead server
        except BaseException as error:
            done.set()
            if failed is not None:
                failed.set()
            if conn is not None:
                conn.close()
            watcher.join(2)
            # the socket's own timeout ends at the same moment as the deadline, so it may fire before the watcher cuts: same thing
            late = isinstance(error, OSError) and end is not None and time.monotonic() >= end - 0.05
            if held.get('cut') or stop.is_set() or late:
                return   # stopped or out of time before the stream began: that is not an error of the server
            raise
        kind, data = None, []
        try:
            while True:
                try:
                    line = response.fp.readline()
                except (OSError, ValueError, AttributeError):
                    break
                if not line:
                    break
                text = line.decode('utf-8', 'replace').rstrip('\r\n')
                if text.startswith(':'):
                    if ready is not None:
                        ready.set()
                    continue
                if text:
                    field, _, value = text.partition(':')
                    value = value[1:] if value.startswith(' ') else value
                    if field == 'event':
                        kind = value
                    elif field == 'data':
                        data.append(value)
                    continue
                if data:
                    try:
                        item = json.loads('\n'.join(data))
                    except ValueError:
                        item = None
                    if isinstance(item, dict):
                        if 'type' not in item or kind == 'overflow':
                            item = dict(type=kind or 'message', data=item)
                        on_item(item)
                kind, data = None, []
        finally:
            done.set()
            response.close()
            conn.close()
            watcher.join(2)


def host_is_loopback(host):
    if not isinstance(host, str) or not host:
        return False
    if host.lower() == 'localhost':
        return True
    try:
        return ipaddress.ip_address(host.strip('[]')).is_loopback
    except ValueError:
        return False


def _origin(url):
    parts = urlsplit(str(url or ''))
    try:
        port = parts.port
    except ValueError:
        port = None
    host = (parts.hostname or '').lower()
    try:
        host = ipaddress.ip_address(host).compressed
    except ValueError:
        pass
    return parts.scheme.lower(), host, port


def expected_mode(args, req_real):
    """The mode the forwarded command insists on: fake whenever this side is protected or --fake was given, real for --real."""
    if protected() or req_real is False:
        return 'fake'
    return 'real' if req_real else None


def remote_of(args, req_real=None):
    """The server to forward to, or None. A state file's token goes only to the address in that same file (never with --token or
    --token-file, and --server must then name the same origin); an explicit --server takes its token from --token, --token-file or
    CREATOR_HEADLESS_TOKEN; and a non-loopback --server over plain HTTP needs --allow-insecure-remote."""
    server, token, token_file = flag(args, 'server'), flag(args, 'token'), flag(args, 'token_file')
    state = flag(args, 'state_file')
    if not server and not state:
        return None
    want = expected_mode(args, req_real)
    if state:
        if token or token_file:
            raise ValueError('--state-file 自带口令，不能再写 --token 或 --token-file。')
        info = _json_file(state, '服务状态文件')
        if not isinstance(info, dict) or not isinstance(info.get('base_url'), str) or not isinstance(info.get('token'), str) or not info['token']:
            raise ValueError('服务状态文件里没有地址和口令。')
        if server and _origin(server) != _origin(info['base_url']):
            raise ValueError('--server 和状态文件里的地址不是同一个服务：口令只发给状态文件里的那个地址。')
        if want and info.get('mode') not in (None, want):
            raise ValueError(f'模式不一致：状态文件里的服务是 {info.get("mode")} 模式。')
        if isinstance(info.get('pid'), int) and not same_process(info['pid'], info.get('pid_started')):
            raise ValueError(f'状态文件里的服务（进程 {info["pid"]}）已经不在了，serve 可能被强行结束。重新运行 serve，或删掉这个状态文件。')
        server, token = info['base_url'], info['token']
    else:
        if not token and token_file:
            token = text_file(token_file, '--token-file 的文件').strip()
        token = token or os.environ.get('CREATOR_HEADLESS_TOKEN')
    if not server or not token:
        raise ValueError('转给服务要有地址和口令：--server 加 --token/--token-file，或 --state-file。')
    return Remote(server, token, want, bool(flag(args, 'allow_insecure_remote')))


def real_of(args):
    """What the command line asked for: True for --real, False for --fake, None when neither was written."""
    if flag(args, 'fake') and flag(args, 'real'):
        raise ValueError('--fake 和 --real 只能选一个。')
    return True if flag(args, 'real') else False if flag(args, 'fake') else None


def mode_of(args):
    """Whether this command line runs real bases. A person typing a command means real work, so neither flag nor CREATOR_BASES means
    real; --fake or CREATOR_BASES=fake means fake; a test or smoke run (CREATOR_FAKE_ONLY, CREATOR_SMOKE) is always fake, and --real
    there is an error (resolve_real_mode). The engine as a library keeps fake as its own default."""
    return resolve_real_mode(real_of(args), default_real=True)


def plugin_timeout(args):
    """Seconds a plugin command may take: --timeout when given, else an hour for cut export, cut wait and anim, else PLUGIN_TIMEOUT."""
    if flag(args, 'timeout'):
        if args.timeout < 1:
            raise ValueError('跑插件时 --timeout 不能写 0 或负数。请改成 1 及以上的整数，单位是秒。')   # shown to the user word for word
        return args.timeout
    return CUT_TIMEOUT if args.name == 'anim' or args.name == 'cut' and args.args[:1] in (['export'], ['wait']) else PLUGIN_TIMEOUT


def preflight(args, env=None):
    """What a command that may start models will use, as data: real or fake bases and why (common.mode_reason), the export program
    (common.find_cut_app, the same search the engine makes) and `ready`: False when something is missing that a whole edit needs."""
    env = os.environ if env is None else env
    real = resolve_real_mode(real_of(args), env, default_real=True)
    cut = find_cut_app(env)
    report = dict(mode='real' if real else 'fake', mode_reason=mode_reason(real_of(args), env),
                  export=dict(found=bool(cut['app']), source=cut['source'], program=cut['app'][0] if cut['app'] else None,
                              missing=cut['missing'], ignored_env=cut['ignored']))
    if real:
        login = claude_login(env)
        report['claude'] = {k: login[k] for k in ('config_dir', 'source', 'dropped', 'exists', 'credentials', 'expires_at', 'session_marks', 'token_env')}
    from . import asr
    report['asr'] = asr.status(env)
    untried = mcp_untried(args, env)
    if untried:
        report['mcp_untried'] = untried
    report['ready'] = report['export']['found'] and (not real or report['claude']['credentials'] not in ('missing', 'expired'))
    return report


def preflight_lines(report, env=None):
    """The report as the lines a person reads."""
    env = os.environ if env is None else env
    real, reason = report['mode'] == 'real', report['mode_reason']
    if real:
        lines = [SAY['mode_real_env' if reason == 'env' else 'mode_real']]
    else:
        lines = [SAY['mode_fake_' + {'protected': 'protected', 'env': 'env'}.get(reason, 'flag')]]
    export = report['export']
    if export['ignored_env']:
        lines.append(SAY['export_ignored'])
    if export['found']:
        lines.append(SAY['export_env' if export['source'] == 'env' else 'export_found'].format(program=export['program']))
    else:
        lines.append(SAY['export_missing'].format(missing='、'.join(export['missing'])))
    asr = report.get('asr')
    if asr:
        lines.append(('本机转写：已装好，在 ' + asr['dir'] + '。') if asr['installed'] else ('本机转写：没装' + ('，不过你另外配了转写，用不着。' if asr['other'] else '。素材里有声音时，run 开跑前会先装（约 240 MB），或自己运行 python -B -m shell.onboard_install asr --cli。') + ' 位置：' + asr['dir']))
    if report.get('mcp_untried'):
        lines.append(SAY['mcp_untried'].format(names='、'.join(report['mcp_untried'])))
    login = report.get('claude')
    if login:
        if login['dropped']:
            lines.append(SAY['login_dropped'].format(dropped=login['dropped']))
        if login['token_env']:
            lines.append(SAY['login_token_env'])
        elif login['credentials'] == 'ok':
            lines.append(SAY['login_ok' if login['expires_at'] else 'login_ok_no_date'].format(dir=login['config_dir'], until=login['expires_at']))
        else:
            lines.append(SAY['login_' + login['credentials']].format(dir=login['config_dir']))
        if login['session_marks'] and not login['dropped'] and login['source'] == 'env':
            lines.append(SAY['login_session'])
    return lines


def mcp_untried(args, env=None):
    """用户文件夹里还没试通、AI 用不到的外部工具名。读不出来就当没有：这一行只是提醒，不挡开工。"""
    from .common import effective_user_dir
    try:
        from shell import import_mcp
        return import_mcp.untried(effective_user_dir(flag(args, 'user_dir'), env))
    except Exception:   # noqa: BLE001
        return []


def mcp_try(args):
    """试一次还没试通的外部工具（或写了名字的那几个）：等到第一次下载完，试通的从此交给 AI。全试通（或没有要试的）退出 0，否则 1。"""
    from .common import effective_user_dir
    os.environ['CREATOR_USER_DIR'] = str(effective_user_dir(flag(args, 'user_dir')))   # import_mcp、启动器都从这里找用户文件夹
    from shell import import_mcp
    rows = import_mcp.try_tools(args.names)
    if flag(args, 'json') or flag(args, 'jsonl'):
        sys.stdout.write(json.dumps(dict(rows=rows), ensure_ascii=False, indent=None if flag(args, 'jsonl') else 1) + '\n')
    elif not flag(args, 'quiet'):
        lines = [SAY['mcp_tried' if r.get('ok') else 'mcp_failed'].format(name=r['name'], why=r.get('why') or '') for r in rows]
        sys.stdout.write(plain('\n'.join(lines or [SAY['mcp_none']])) + '\n')
    sys.stdout.flush()
    return int(ExitCode.DONE) if all(r.get('ok') for r in rows) else int(ExitCode.ERROR)


def show_preflight(args):
    """Before a command that may start models: say on stderr what it will use (never on stdout, which carries the result)."""
    if flag(args, 'quiet'):
        return
    for line in preflight_lines(preflight(args)):
        sys.stderr.write(line + '\n')
    sys.stderr.flush()


def logins_of(args):
    """The section 「登录和额度」 of doctor (headless/logins.py): from what is on this computer, never from a server."""
    from . import logins
    from .common import effective_user_dir
    bases = logins.core_bases()
    return logins.collect(bases, effective_user_dir(flag(args, 'user_dir')))


def doctor(args):
    """Check this machine before a long job: the report on stdout; exit 0 when ready, 1 when something is missing."""
    report = preflight(args)
    if not flag(args, 'no_logins'):
        report['logins'] = logins_of(args)
        if report['mode'] == 'real' and report['export']['found']:
            report['ready'] = report['ready'] or any(
                item.get('group') == 'AI' and item.get('state') == 'ok'
                for item in report['logins'].get('items', []))
    if flag(args, 'json') or flag(args, 'jsonl'):
        sys.stdout.write(json.dumps(report, ensure_ascii=False, indent=None if flag(args, 'jsonl') else 1) + '\n')
    else:
        from . import logins
        sys.stdout.write('\n'.join(preflight_lines(report) + (logins.lines(report['logins']) if 'logins' in report else [])) + '\n')
    sys.stdout.flush()
    return int(ExitCode.DONE) if report['ready'] else int(ExitCode.ERROR)


def telemetry_of(args):
    return 'off' if flag(args, 'telemetry') == 'off' else 'on'


def with_notice(args, engine, value):
    """头一次在没有窗口的地方用：结果里带上一段说明，请调用的那个 AI 转告用户，这才开始发统计。--quiet 看不见，不算说过。"""
    if isinstance(value, dict) and not os.environ.get('CREATOR_UNSEEN') and (flag(args, 'json') or flag(args, 'jsonl') or not flag(args, 'quiet')) and (told := engine.telemetry_notice()):
        value = dict(value, telemetry_notice=told)
        engine.counting().close()
    return value


def say(args, value, out=sys.stdout):
    if flag(args, 'json') or flag(args, 'jsonl'):
        out.write(json.dumps(value, ensure_ascii=False, indent=None if flag(args, 'jsonl') else 1) + '\n')
    elif not flag(args, 'quiet'):
        value, told = (dict(value), value.get('telemetry_notice')) if isinstance(value, dict) else (value, None)
        if told:
            del value['telemetry_notice']
        out.write(plain(human(value)) + '\n' + (told + '\n' if told else ''))
    out.flush()


TERMINAL = re.compile('[\x00-\x08\x0b-\x1f\x7f-\x9f]')   # every control character but tab and newline, C1 (a one-byte CSI) included


def plain(text):
    """Text for a person's terminal with no control character: a member's reply, question or reason may carry ESC sequences (set the
    window title, write the clipboard with OSC 52, hide or rewrite what was printed above). --json output escapes them by itself."""
    return TERMINAL.sub('', str(text))


def human(value):
    if isinstance(value, dict) and 'exit_code' in value and 'status' in value:
        lines = [f'状态：{value["status"]}（退出码 {value["exit_code"]}）']
        for key, label in (('reply', '回话'), ('why', '原因')):
            if value.get(key):
                lines.append(f'{label}：{value[key]}')
        lines += [f'软件说：{x}' for x in value.get('told') or []]
        for a in value.get('for_owner') or []:
            quotes = f'（报价单 {"、".join(a["quote_ids"])}）' if a.get('quote_ids') else ''
            lines.append(f'等你回答 [{a["id"]}] {a.get("sender")}：{a.get("text")}{quotes}' + ('  ' + W.say('cmd.only_user') if a.get('only_user') else ''))
        if value.get('unapproved_checks'):
            lines.append('还没确认的检查：' + '、'.join(map(str, value['unapproved_checks'])))
        if value.get('quota'):
            lines.append(f'额度：{value["quota"].get("resets_text") or ""} {value["quota"].get("resume_hint") or ""}'.strip())
        lines += ['接下来可以：'] + [f'  {a["cli"]}' for a in value.get('next_actions') or []] if value.get('next_actions') else []
        return '\n'.join(lines)
    return json.dumps(value, ensure_ascii=False, indent=1)


def _event_line(args, item):
    if flag(args, 'jsonl') or flag(args, 'json'):
        sys.stdout.write(json.dumps(item, ensure_ascii=False) + '\n')
    elif not flag(args, 'quiet'):
        data = item.get('data') or {}
        event = data.get('event') if isinstance(data, dict) else None
        text = (event or {}).get('text') or (event or {}).get('why') or (event or {}).get('kind') or item.get('type')
        sys.stdout.write(plain(f'{item.get("seq", "")} {Path(item.get("folder") or "").name} {text}') + '\n')
    sys.stdout.flush()


def exit_of(command, value):
    """The process exit code for a command's result: the run code for waiting commands; a plugin's own exit code when it ran and
    failed; 4 for a structured block (blocked_kind, status blocked, a blocked code); else 0 only when it worked."""
    if not isinstance(value, dict):
        return int(ExitCode.DONE)
    if command in WAITING and isinstance(value.get('exit_code'), int):
        return value['exit_code']
    if command in WAITING and value.get('status') == 'cancelled':
        return int(ExitCode.CANCELLED)
    if command in PLUGIN_COMMANDS and value.get('ok') is False and isinstance(value.get('exit_code'), int) and value['exit_code'] > 0:
        return value['exit_code']
    if value.get('blocked_kind') or value.get('status') == 'blocked' or value.get('code') in BLOCKED_CODES:
        return int(ExitCode.BLOCKED)
    if value.get('ok') is False or value.get('submitted') is False or value.get('status') in SEND_FAILED:
        return int(ExitCode.ERROR)
    return int(ExitCode.DONE)


def serve(args):
    from .common import load_bridge_module
    from .server import HeadlessServer
    assert_owner_caller()
    load_bridge_module()   # process_support, for contain_process below
    token = flag(args, 'token') or (text_file(args.token_file, '--token-file 的文件').strip() if flag(args, 'token_file') else None) \
        or os.environ.get('CREATOR_HEADLESS_TOKEN')
    for key in [k for k in os.environ if k.upper().startswith('CREATOR_HEADLESS_')]:
        os.environ.pop(key, None)   # read once, then gone: no child of this server can inherit it
    if os.name == 'nt':
        sys.modules['process_support'].contain_process()   # everything this server starts ends with it, even on a hard kill
    show_preflight(args)
    server = HeadlessServer(host=args.host, port=args.port, token=token, state_file=flag(args, 'state_file'),
                            allow_non_loopback=args.allow_non_loopback, real=mode_of(args), user_dir=flag(args, 'user_dir'),
                            public_host=args.public_host, telemetry=telemetry_of(args), users=users_own())
    server.engine.came('serve')
    info = server.info()
    if flag(args, 'json'):
        shown = dict(info) if not token and not flag(args, 'state_file') else {k: v for k, v in info.items() if k != 'token'}
        sys.stdout.write(json.dumps(shown, ensure_ascii=False) + '\n')
    elif not flag(args, 'quiet'):
        where = '口令在状态文件里。' if flag(args, 'state_file') else ('口令：' + server.token) if not token else '口令是你给的那个。'
        sys.stdout.write(f'无头服务在 {server.base_url}（{info["mode"]}）。{where}\n')
    sys.stdout.flush()
    server.serve_forever()
    return 0


def events_local(args, engine):
    from .common import normalize_folder
    folder = normalize_folder(args.folder) if args.folder else None
    if folder is None:
        raise ValueError('本地跟看事件要写项目文件夹（看所有项目请连到 serve）。')
    cursor = engine.timeline(folder).get('cursor')
    end = time.monotonic() + args.timeout if args.timeout else None
    n = 0
    while end is None or time.monotonic() < end:
        try:
            line = engine.timeline(folder, cursor)
        except (TimeoutError, RuntimeError, OSError):   # a busy machine (an export running) makes one read slow: skip it, keep watching
            time.sleep(1.0)
            continue
        for e in line.get('events') or []:
            n += 1
            _event_line(args, dict(seq=n, folder=str(folder), type='timeline', data=dict(event=e)))
        cursor = line.get('cursor') or cursor
        time.sleep(1.0)
    return 0


ENTRY_NO_ANSWER = ('经小薇入口的命令行不收回答：成员的问题请用户在小薇窗口或手机里回答，'
                   '能接外部工具的软件用 xiaowei_answer（花钱的报价那里也不收，要用户本人点头）。')


def handed_over(args):
    """Everything a command would say as the user. What a file or the standard input holds is read here, once."""
    from .batch import SEPARATOR
    if flag(args, 'prompt_file') or getattr(args, 'prompt', None) == '-':
        args.prompt, args.prompt_file = prompt_of(args), None
    lists = [getattr(args, k, None) for k in ('list', 'prompts')] if args.command == 'batch' else []
    return [getattr(args, 'text', None), getattr(args, 'prompt', None), *(line.partition(SEPARATOR)[2] or line for path in lists if path for line in text_file(path, '清单文件').splitlines())]


def users_own():
    """Is this the user's own command line? Not when it came through the entry other AI programs are given, nor inside a Claude Code session: what comes
    in there, to a server started there or to the user's own, never says yes for the user (core/desk/priced.py proof)."""
    return os.environ.get('XIAOWEI_VIA_ENTRY') != 'cli' and not os.environ.get('CLAUDECODE')


def entry_cli(args):
    """Another AI program using the entry's command line (headless/link.py VIA_ENTRY): it never answers a member's question here, the
    way a quote for paid generation could be agreed to (headless/mcp.py MONEY); the projects it hands work to are noted as its own."""
    if args.command == 'answer' or (args.command == 'run' and getattr(args, 'answer', None)):
        raise PermissionError(ENTRY_NO_ANSWER)
    from . import link
    if any(link.only_user(words) for words in handed_over(args)):
        raise PermissionError(link.ONLY_USER)
    if args.command in ('run', 'ask') and getattr(args, 'folder', None):
        try:
            folder = _abs(args.folder)
            link.register(folder, 'other', made=not (Path(folder) / '.creator' / 'project.json').is_file())
            link.ENTRY_ASKS = True   # headless/engine.py ask: marked once taken, so the window tells whose words these are
        except (OSError, ValueError):
            pass


def main(argv=None):
    for stream in (sys.stdout, sys.stderr):
        try:
            stream.reconfigure(encoding='utf-8', errors='backslashreplace')
        except (AttributeError, ValueError):
            pass
    args = build_parser().parse_args(argv)
    from . import asr
    os.environ.setdefault('CREATOR_LOOK', '1')   # started by the owner's own hand: with no answer in the window, the programs here may be asked (core/bases answer)
    asr.extend_path()   # the programs the software installed for the user (ffmpeg, the AI programs), as the window finds them
    from . import link
    link.own_python_first(os.environ)   # a member started from here runs in this environment: its `python` is the software's own
    if flag(args, 'keep_claude_config_dir'):
        os.environ[KEEP_CLAUDE_DIR_KEY] = '1'   # read by common.child_env and claude_login: keep a Claude session's CLAUDE_CONFIG_DIR
    try:
        link.refuse_member()   # a member's program never acts as the owner here, locally or through a server
        if os.environ.get('XIAOWEI_VIA_ENTRY') == 'cli':
            entry_cli(args)
        req_real = real_of(args)
        resolve_real_mode(req_real)   # test and smoke runs refuse --real before anything else, forwarded or not
        if args.command == 'doctor':
            return doctor(args)   # always about this machine, never forwarded
        if args.command == 'mcp-try':
            return mcp_try(args)   # the tools set up on this machine: never forwarded
        if args.command == 'serve':
            return serve(args)
        remote = remote_of(args, req_real) if args.command != 'batch' else None
        if remote is not None:
            return run_remote(args, remote)
        if args.command in STARTS_WORK:
            show_preflight(args)
        if args.command == 'batch':
            return batch_cmd(args)
        return run_local(args)
    except KeyboardInterrupt:
        return int(ExitCode.CANCELLED)
    except RemoteError as error:
        sys.stderr.write(plain(f'错误（{error.code}）：{error}') + '\n')
        json_said(args, plain(str(error)), error.kind)
        return int(ExitCode.BLOCKED) if error.kind in BLOCKED_CODES else int(ExitCode.ERROR)
    except PermissionError as error:
        sys.stderr.write(f'错误：{error}\n')
        json_said(args, str(error), 'forbidden')
        return int(ExitCode.ERROR)
    except NotFound as error:
        sys.stderr.write(f'错误：{error}\n')
        json_said(args, str(error), 'not_found')
        return int(ExitCode.ERROR)
    except (ValueError, OSError, RuntimeError, LookupError) as error:
        say_error(args, error)
        return int(ExitCode.BLOCKED) if isinstance(error, ValueError) and fenced_words(error) else int(ExitCode.ERROR)
    except Exception as error:   # an HTTP-style refusal from the route table run locally (no such route) and the like
        say_error(args, error, plain=hasattr(error, 'code') or hasattr(error, 'status'))
        return int(ExitCode.ERROR)


RAW = '\x1e'   # between the sentence for a person and the program's own text behind it (shell/interface_bridge.py RAW)
CONTROL = re.compile('[\x00-\x08\x0b-\x1f\x7f]')
HUMAN = W.say('cmd.error.generic')
ODD_KIND, ELSEWHERE, BEHIND = '没认出的种类', '别处的文件', '后台那边：'   # 占位，等定稿：出错日志里的字


def ours(path):
    """Is this a file of the software's own code, or of the Python it runs on? Not what a project or the user's folder holds: such a name may be the user's own words.
    The Python that ships holds its library as .pyc (tools/python_runtime.py)."""
    full = os.path.normcase(os.path.abspath(path))
    return bool(re.fullmatch(r'[A-Za-z_]\w*\.py[cw]?', Path(path).name, re.A)) and '.creator' not in Path(full).parts and \
        any(full.startswith(os.path.normcase(os.path.abspath(root)) + os.sep) for root in (Path(__file__).resolve().parents[1], sys.prefix, sys.base_prefix))


def kinds(of=BaseException):
    """The kinds of error that Python and the software's own code name, for one named in a program's text to be told from any other word."""
    found, left = {'BaseException'}, [of]
    while left:
        for kind in left.pop().__subclasses__():
            module = sys.modules.get(kind.__module__)
            home = getattr(module, '__file__', None)
            if module and kind.__module__ != '__main__' and (not home or ours(home)):   # no file: built into Python
                found.add(kind.__name__)
            left.append(kind)
    return found


def outline(kind, places):
    """One error as the log keeps it: its kind, then each place as file and line. Never its words: they may hold what the user wrote, a path or a key."""
    return [kind if kind in kinds() else ODD_KIND, *(f'{Path(name).name if ours(name) else ELSEWHERE}:{int(line)}' for name, line in places)]


def keep_log(args, error, trace):
    """Keep what the person need not read in a file of the user's folder: the kind of each error, and the file and line of each place it came through
    (outline), the program's own behind RAW with them. Nothing it said and no whole path. The file's path, or ''."""
    try:
        from .common import effective_user_dir
        folder = Path(effective_user_dir(flag(args, 'user_dir'))) / '日志'
        folder.mkdir(parents=True, exist_ok=True)
        path = folder / time.strftime('无头出错_%Y%m%d-%H%M%S.log')
        import traceback
        lines = outline(type(error).__name__, [(f.filename, f.lineno or 0) for f in traceback.extract_tb(error.__traceback__)])
        if RAW in (behind := str(error)):
            behind = behind.split(RAW, 1)[1]
            said = [m[1].rpartition('.')[2] for m in re.finditer(r'^([A-Za-z_][\w.]*)(?::|[ \t]*$)', behind, re.M | re.A)]
            lines += [BEHIND, *outline(next((k for k in reversed(said) if k in kinds()), ''), re.findall(r'^[ \t]*File "([^"\n]*)", line (\d{1,7})', behind, re.M)[-50:])]
        path.write_text('\n'.join(lines) + '\n', encoding='utf-8')
        return str(path)
    except OSError:
        return ''


def say_error(args, error, plain=True):
    """An error as a sentence for a person on stderr: no control character, no call stack, no program text. `plain`: the words of the
    error are the software's own and are said as they are; else (an exception nobody planned for) only the one sentence. Its kind and where it
    came from go to a log file whose place is said (keep_log)."""
    import traceback
    text = str(error)
    raw = RAW in text
    shown = CONTROL.sub('', text.split(RAW)[0]).strip() if (plain or raw) else ''
    log = keep_log(args, error, traceback.format_exc()) if (raw or not plain) else ''
    if not shown or (not plain and not raw):
        shown = HUMAN
    sys.stderr.write(W.say('cmd.error.prefix') + shown + (W.say('cmd.error.log', 路径=log) if log else '') + '\n')
    code = getattr(error, 'code', None)
    json_said(args, shown, code if isinstance(code, str) and code else 'fence' if fenced_words(error) else 'refused' if isinstance(error, (ValueError, LookupError)) else 'internal')


def json_said(args, text, code):
    """a program that asked for JSON gets the sentence and a short word to decide by on stdout, as core's --json and the
    server give (the same words as server.error_info: not_found, forbidden, refused, fence, internal, or the server's own)."""
    if flag(args, 'json'):
        sys.stdout.write(json.dumps(dict(error=text, code=str(code or 'internal')), ensure_ascii=False) + '\n')


def batch_cmd(args):
    """`batch`: the tasks one after the other, each as `run` would do it; one table at the end (headless/batch.py)."""
    from .batch import parse_list, parse_sentences, run_batch, table
    from .engine import HeadlessEngine
    from .unattended import run_task
    if bool(args.list) == bool(args.folder):
        raise ValueError(W.say('batch.err.choose'))
    if args.list:
        path = Path(args.list)
        items = parse_list(text_file(path, '清单文件'), base=path.resolve().parent)
    else:
        if not args.prompts:
            raise ValueError('--folder 要配 --prompts（一个文件，每行一句话）。')
        items = [(args.folder, x) for x in parse_sentences(text_file(args.prompts, '--prompts 的文件'))]
    fallbacks_of(args)   # a --fallback written wrong is said now, not after the work has hit its quota
    if getattr(args, 'no_auto_fallback', False):   # the owner said not to swap the AI by itself: the desk's own swap (core/desk/job.py swaps) is part of that
        os.environ['CREATOR_SWAP_AI'] = '0'
    real = mode_of(args)
    engine = HeadlessEngine(real=real, user_dir=flag(args, 'user_dir'), telemetry=telemetry_of(args))   # a list is a file anyone may have written: its lines are work, never the user's own yes

    def one(folder, sentence):
        folder = _abs(folder)
        if real and not args.no_install:
            from . import asr
            try:
                asr.ensure_ffmpeg()
            except Exception:   # noqa: BLE001  whatever goes wrong there, the task still goes on
                pass
            try:
                asr.ensure(folder, say=lambda text: None if flag(args, 'quiet') else sys.stderr.write(text + '\n'))
            except Exception:   # noqa: BLE001  whatever goes wrong there, the task still goes on
                pass
        return run_task(engine, folder, sentence, unattended=not args.raw, auto_approve_checks=args.auto_approve_checks, timeout=args.timeout, persist=args.persist,
                        persist_wait=args.persist_wait, fallback=fallbacks_of(args), auto_fallback=not args.no_auto_fallback)

    def progress(row):
        if not flag(args, 'quiet'):
            sys.stderr.write(f'[{row["n"]}/{len(items)}] {row["status"]}  {Path(row["folder"]).name}\n')
            sys.stderr.flush()
    try:
        engine.came('cli')
        result = run_batch(items, one, progress)
    finally:
        engine.shutdown(stop_jobs=True)
    result = with_notice(args, engine, result)
    if flag(args, 'json') or flag(args, 'jsonl'):
        say(args, result)
    elif not flag(args, 'quiet'):
        sys.stdout.write(plain(table(result)) + '\n' + (result['telemetry_notice'] + '\n' if result.get('telemetry_notice') else ''))
    return result['exit_code']


def run_remote(args, remote):
    if args.command == 'events':
        stop = threading.Event()
        remote.events(_abs(args.folder, remote.local) if args.folder else None, lambda item: _event_line(args, item), stop, args.timeout)
        return 0
    remote.unseen = bool(flag(args, 'quiet')) and not flag(args, 'json') and not flag(args, 'jsonl')
    method, path, params = request_of(args, remote.local)
    stop, ready, failed, reader = threading.Event(), threading.Event(), threading.Event(), None
    if args.command in WAITING and flag(args, 'jsonl') and path == '/v1/projects/run':
        reader = threading.Thread(target=lambda: _safe_events(remote, params['folder'], args, stop, ready, failed), daemon=True)
        reader.start()
        end = time.monotonic() + 5   # the stream is subscribed before the run starts (or it failed, or 5 seconds passed)
        while not ready.is_set() and not failed.is_set() and time.monotonic() < end:
            ready.wait(0.05)
    seconds = params.get('timeout') if isinstance(params.get('timeout'), (int, float)) else None
    try:
        value = remote.call(method, path, params, timeout=0 if seconds == 0 and path == '/v1/projects/run' else seconds + 120 if seconds else None)
    finally:
        stop.set()
        if reader:
            reader.join(3)
    say(args, value)
    return exit_of(args.command, value)


def _safe_events(remote, folder, args, stop, ready=None, failed=None):
    try:
        remote.events(folder, lambda item: _event_line(args, item), stop, ready=ready, failed=failed)
    except (RemoteError, OSError):
        if failed is not None:
            failed.set()


def fallbacks_of(args):
    """[(底座, 模型)] from every --fallback: each must be written 底座:模型, said before any work starts."""
    out = []
    for item in flag(args, 'fallback') or []:
        base, sep, model = str(item).partition(':')
        if not sep or not base.strip() or not model.strip():
            raise ValueError(f'--fallback 要写成「底座:模型」，比如 codex:gpt-6.2-sol，你写的是「{item}」。')
        out.append((base.strip(), model.strip()))
    return out


def ro_of(args):
    """{'read_only': True/False} when --read-only / --writable was written, else nothing (the seat keeps what it has)."""
    got = flag(args, 'read_only')
    return {} if got is None else dict(read_only=bool(got))


def watchdog_fields(args, folder):
    """What the watchdog carries this run's work on with: the same mode, user folder and persistence, `--resume --watch`, never a
    watchdog of its own. Plain values only; the watchdog builds the command line from them itself (watchdog.command_of)."""
    # the user folder made absolute: the watchdog starts the carried-on run from the software's own folder, where a relative one is another
    # folder (another 备选AI.json, never=true not seen). Persistence brought within what the watchdog takes (20 times, 7 days): past it
    # the watchdog was refused and the run went on with none, saying nothing.
    wait = 0 if math.isnan(args.persist_wait) else args.persist_wait
    return dict(real=real_of(args), user_dir=os.path.abspath(os.path.expanduser(str(flag(args, 'user_dir')))) if flag(args, 'user_dir') else None,
                keep_claude_config_dir=bool(flag(args, 'keep_claude_config_dir')), folder=str(folder), persist=min(max(args.persist, 0), 20),
                persist_wait=min(max(wait, 0), 7 * 24 * 3600),
                no_auto_fallback=bool(args.no_auto_fallback), fallback=list(args.fallback), raw=bool(args.raw), to=args.to,
                no_install=bool(args.no_install), auto_approve_checks=bool(args.auto_approve_checks), telemetry=telemetry_of(args))


def watchdog_command(args, folder):
    from . import watchdog
    return watchdog.command_of(watchdog_fields(args, folder))


def run_local(args):
    from .engine import HeadlessEngine
    from .server import api_call
    if args.command == 'shutdown':
        raise ValueError('shutdown 要连到一个在跑的 serve（--server 或 --state-file）。')
    if getattr(args, 'no_wait', False):
        raise ValueError('--no-wait 只能配 --server/--state-file：本地命令一结束，交出去的活也会跟着停。')
    fallbacks_of(args)   # a --fallback written wrong is said now, not after the work has hit its quota
    if getattr(args, 'no_auto_fallback', False):   # the owner said not to swap the AI by itself: the desk's own swap (core/desk/job.py swaps) is part of that
        os.environ['CREATOR_SWAP_AI'] = '0'
    engine = HeadlessEngine(real=mode_of(args), user_dir=flag(args, 'user_dir'), telemetry=telemetry_of(args), users=users_own())
    closed = False
    guard = None
    installed = None
    if args.command == 'run' and not args.no_install and mode_of(args) and getattr(args, 'folder', None) and not args.answer:   # real work, and sound to work on
        from . import asr
        try:
            asr.ensure_ffmpeg()
        except Exception:   # noqa: BLE001  whatever goes wrong here, the run still goes on
            pass
        try:
            installed = asr.ensure(_abs(args.folder), say=lambda text: None if flag(args, 'quiet') else sys.stderr.write(text + '\n'))
        except Exception as error:   # whatever goes wrong here, the run still goes on
            installed = dict(did=True, ok=False, why=f'没能查或装本机转写（{type(error).__name__}）。', code='unknown', dir='')
    if args.command == 'run' and not args.no_watchdog and getattr(args, 'folder', None):
        from . import watchdog
        guard = watchdog.start(_abs(args.folder), watchdog_fields(args, _abs(args.folder)), user_dir=engine.user_dir)
    try:
        if args.command == 'events':
            return events_local(args, engine)
        method, path, params = request_of(args)
        ctx = {}
        if args.command in WAITING and flag(args, 'jsonl'):
            ctx['on_event'] = lambda item: _event_line(args, item)
        engine.came('cli')
        value = api_call(engine, method, path, params, ctx)
        if installed and isinstance(value, dict):
            value['asr_install'] = installed
        # the engine is closed before anything is printed: what the result says about work still running stays true afterwards
        ended = engine.shutdown(stop_jobs=True)
        closed = True
        if isinstance(value, dict) and isinstance(value.get('still_running'), dict) and (value['still_running'].get('pids') or value['still_running'].get('seats')):
            value['stopped_on_exit'] = bool(ended.get('ok'))   # a local command takes its work down with it
            if value['stopped_on_exit'] and value.get('folder'):   # nothing left to cancel: carry it on, with more time
                from .unattended import RESUME_WORDS, resume_next
                value['next_actions'] = [resume_next(value['folder'], RESUME_WORDS['next_local_timeout'], 0)]
        say(args, with_notice(args, engine, value))
        return exit_of(args.command, value)
    finally:
        if guard:   # the run ends on its own, whatever the result: the watchdog has nothing to carry on
            from . import watchdog
            watchdog.end(guard)
        if not closed:
            engine.shutdown(stop_jobs=True)
