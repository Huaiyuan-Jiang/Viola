"""Loopback HTTP + SSE server for the headless engine.

Every route needs `Authorization: Bearer <token>` (compared in constant time); the token never goes in a URL. Requests whose Host is
not one of this server's own addresses, or that carry a foreign Origin, are refused (DNS rebinding, cross-site pages); no CORS header
is ever sent. Framing is strict: one Host, Origin, Authorization and Content-Length each, no Transfer-Encoding, a decimal length of at
most 10 digits that matches the body, no 100 Continue before the request is known to be allowed; bodies are JSON, 2 MiB at most.
Headers and body each have an absolute deadline (HEADER_SECONDS, BODY_SECONDS) whatever the client trickles. At most MAX_CONNECTIONS
connections are read at once and at most MAX_WORKERS authenticated requests run at once; a full server answers 503 within a short
non-blocking budget. A client may send X-Creator-Expected-Mode (fake or real); a server in the other mode answers 409. The same route
table (ROUTES, api_call) serves the local command line, so the CLI behaves the same whether it talks to a server or runs the engine.

Errors carry a controlled `code` (common.ERROR_WORDS, plus http codes) beside their words, so a client decides by code, not by text."""
import ctypes
import errno
import ipaddress
import json
import os
import queue
import re
import secrets
import socket
import stat
import sys
import threading
import time
from http.server import BaseHTTPRequestHandler, ThreadingHTTPServer
from pathlib import Path
from urllib.parse import parse_qs, urlsplit

from .common import (MEMBER_WHY, VERSION, Conflict, NotFound, assert_owner_caller, fenced_words, linked, normalize_folder, process_started,
                     same_process)
from . import timers
from .engine import NOT_USER, HeadlessEngine, _ib
from .unattended import PERSIST_WAIT, WAIT_DEFAULT, resume_now, run_task

MAX_BODY_BYTES = 2 * 1024 * 1024
MAX_LENGTH_DIGITS = 10   # a Content-Length with more digits is too large without being turned into a number
DRAIN_BYTES = 16 * 1024 * 1024   # read off after a 413 so the client hears it, for at most DRAIN_SECONDS
DRAIN_SECONDS = 0.5
HEADER_SECONDS = 10.0        # the whole request line and headers (and an idle keep-alive) must arrive within this
BODY_SECONDS = 30.0          # the body gets at most this long (a small body much less, see _body_seconds)
REQUEST_TIMEOUT = 15.0       # every write, and a stalled SSE reader
MAX_CONNECTIONS = 128        # connections read at once (before the token is known)
MAX_WORKERS = 64             # authenticated requests running at once
BUSY_BUDGET = 0.2            # how long the accept loop may spend telling a client the server is full
PING_SECONDS = 15
SSE_IDLE_MAX = 6 * 3600      # an event stream that carried nothing but heartbeats this long is closed
LOOPBACK_NAMES = ('localhost',)
WILDCARD = ('0.0.0.0', '::', '')
CLOSING_CODES = (400, 401, 403, 404, 405, 408, 409, 413, 417, 500, 503)
MODE_HEADER = 'X-Creator-Expected-Mode'
NOT_USER_HEADER = 'X-Creator-Not-User'   # sent by a command line another AI program runs (headless/cli.py Remote): it only ever takes the user's voice away
SINGLE_HEADERS = ('Host', 'Origin', 'Authorization', 'Content-Length', MODE_HEADER, NOT_USER_HEADER, 'Expect')
# Paths in error words: anything quoted that holds a drive or a / path, a drive path up to the end of the line or a CJK mark (spaces
# included), a UNC path, and any absolute POSIX path of two or more parts.
PATHS = re.compile(r'''(["'「“])(?:[A-Za-z]:[\\/]|\\\\|/)[^"'」”\n]*\1'''
                   r'''|(?:[A-Za-z]:[\\/]|\\\\)[^\n"'<>|，。；：）)」]*'''
                   r'''|(?<![\w.:/])/(?:[^\s/"'<>|，。；：）)]+/)+[^\s"'<>|，。；：）)]*''')
LAST_SHUTDOWN = '最后一次关服.json'


class HttpError(Exception):
    def __init__(self, code, message, kind=None):
        super().__init__(message)
        self.code = code
        self.kind = kind or f'http_{code}'


def is_loopback(host):
    if not isinstance(host, str):
        return False
    if host.lower() in LOOPBACK_NAMES:
        return True
    try:
        return ipaddress.ip_address(host.strip('[]')).is_loopback
    except ValueError:
        return False


def check_host(host, allow_non_loopback=False, token=''):
    if not isinstance(host, str) or not host.strip():
        raise ValueError('要写监听地址。')
    if is_loopback(host):
        return host
    if allow_non_loopback and token:
        return host
    raise ValueError(f'只监听本机（127.0.0.1、localhost、::1）；{host} 不是本机地址。确实要对外监听必须同时写 --allow-non-loopback 和你自己给的口令。')


def scrub(text, limit=500):
    """Text safe to send over the network: no absolute path (quoted ones whole, drive paths with spaces), no core raw output, bounded."""
    text = str(text or '').split(_ib.RAW)[0]
    return PATHS.sub('<路径>', text)[:limit]


# ---- routes: (method, path) -> handler(engine, params, ctx) ----

def _need(params, name, kind=str):
    value = params.get(name)
    if value is None or (kind is str and (not isinstance(value, str) or not value.strip())):
        raise ValueError(f'缺少参数 {name}。')
    if kind is not str and not isinstance(value, kind):
        raise ValueError(f'参数 {name} 的类型不对。')
    return value


def _int(params, name, default):
    value = params.get(name, default)
    if isinstance(value, bool):
        raise ValueError(f'参数 {name} 要是整数。')
    try:
        return int(value)
    except (TypeError, ValueError):
        raise ValueError(f'参数 {name} 要是整数。') from None


def _float(params, name, default):
    value = params.get(name, default)
    if isinstance(value, bool):
        raise ValueError(f'参数 {name} 要是秒数。')
    try:
        out = float(value)
    except (TypeError, ValueError):
        raise ValueError(f'参数 {name} 要是秒数。') from None
    if out != out or out in (float('inf'), float('-inf')):
        raise ValueError(f'参数 {name} 要是秒数。')
    return out


def _bool(params, name, default=False):
    value = params.get(name, default)
    if isinstance(value, str):
        return value.lower() in ('1', 'true', 'yes')
    return value is True


def _ro(params):   # read_only only when a boolean was given; absent keeps what the seat has
    return params['read_only'] if isinstance(params.get('read_only'), bool) else None


def _args(params, name='args'):
    value = params.get(name, [])
    if not isinstance(value, list) or not all(isinstance(a, str) for a in value):
        raise ValueError(f'参数 {name} 要是字符串列表。')
    return value


def _rules(params):
    value = params.get('rules')
    if value is not None and not isinstance(value, str):
        raise ValueError('rules 要是规矩的文字。')
    return value


def _run(engine, p, ctx):
    answer = p.get('answer_question')
    if isinstance(answer, dict):
        to = answer.get('to')
        if to is not None and not isinstance(to, str):
            raise ValueError('answer_question.to 要是成员名。')
        answer = dict(id=_int(answer, 'id', None), text=_need(answer, 'text'), to=to)
    elif isinstance(answer, list) and len(answer) == 2:
        answer = dict(id=_int(dict(id=answer[0]), 'id', None), text=_need(dict(text=answer[1]), 'text'))
    elif answer is not None:
        raise ValueError('answer_question 要写成 {"id": 编号, "text": "答复"}。')
    card = p.get('card')
    if card is not None and not isinstance(card, dict):
        raise ValueError('card 要是一个 JSON 对象。')
    return run_task(engine, _need(p, 'folder'), p.get('prompt') if not answer else None, to=p.get('to') or 'viola',
                    unattended=_bool(p, 'unattended', True), auto_approve_checks=_bool(p, 'auto_approve_checks'), answer_question=answer,
                    resume_existing=_bool(p, 'resume'), timeout=_float(p, 'timeout', WAIT_DEFAULT), on_event=ctx.get('on_event'),
                    close_on_exit=_bool(p, 'close_on_exit', True), cancel_on_timeout=_bool(p, 'cancel_on_timeout'), card=card,
                    tell_only=_bool(p, 'tell_only'), rules=_rules(p), persist=_int(p, 'persist', 0), persist_wait=_float(p, 'persist_wait', PERSIST_WAIT), watch=_bool(p, 'watch'), fallback=_fallback(p), auto_fallback=_bool(p, 'auto_fallback'))


def _fallback(p):
    got = p.get('fallback') or []
    if not isinstance(got, list) or not all(isinstance(x, dict) and isinstance(x.get('base'), str) and isinstance(x.get('model'), str) and x['base'] and x['model'] for x in got):
        raise ValueError('fallback 要写成 [{"base": "底座", "model": "模型"}, …]。')
    return [(x['base'], x['model']) for x in got]


def _answer_and_run(engine, p, ctx):
    return _run(engine, dict(p, answer_question=dict(id=p.get('question'), text=p.get('text'), to=p.get('to')) if 'question' in p else p.get('answer_question')), ctx)


def _health(engine, p, ctx):
    sessions = engine.list_sessions()
    cut = getattr(engine, 'cut_app', None) or {}
    return dict(ok=True, version=VERSION, mode='real' if engine.real else 'fake', real=engine.real, telemetry='on' if engine.telemetry else 'off',
                export=dict(found=bool(cut.get('app')), source=cut.get('source')), open_projects=len(sessions), sessions=sessions)


def _shutdown(engine, p, ctx):
    stop = ctx.get('shutdown')
    if not stop:
        raise ValueError('这里没有可以关的服务。')
    stop_jobs = _bool(p, 'stop_jobs', True)
    if not stop_jobs:   # decided by the engine in one step with everything still at work (this request itself not counted)
        got = engine.shutdown(stop_jobs=False, pending=max(0, int(ctx.get('pending') or 0)))
        if got.get('kept'):
            raise Conflict(f'还有 {len(got.get("busy") or [])} 项工作在进行，没有关：要停下再关就带上 stop_jobs。')
    stop(stop_jobs)
    return dict(ok=True, shutting_down=True)


F = lambda p: _need(p, 'folder')   # noqa: E731
ROUTES = {
    ('GET', '/v1/health'): _health,
    ('GET', '/v1/projects'): lambda e, p, c: dict(ok=True, sessions=e.list_sessions()),
    ('POST', '/v1/projects/recents'): lambda e, p, c: e.recents_summary(_need(p, 'folders', list)),
    ('POST', '/v1/projects/recent-states'): lambda e, p, c: dict(ok=True, projects=e.recent_states(_need(p, 'folders', list))),
    ('POST', '/v1/projects/plan-peek'): lambda e, p, c: dict(ok=True, projects=e.plan_peek(_need(p, 'folders', list))),
    ('POST', '/v1/projects/open'): lambda e, p, c: e.open_project(F(p), keep_open=p.get('keep_open') is not False),
    ('POST', '/v1/projects/close'): lambda e, p, c: e.close_project(F(p), _bool(p, 'stop_jobs')),
    ('POST', '/v1/projects/init'): lambda e, p, c: e.project_init(F(p), p.get('name'), p.get('base'), p.get('model'), p.get('team_file'),
                                                                  p.get('plugins'), p.get('title'), p.get('trade'), _rules(p)),
    ('POST', '/v1/projects/rules'): lambda e, p, c: e.set_rules(F(p), _need(p, 'rules')),
    ('POST', '/v1/projects/rename'): lambda e, p, c: e.project_rename(F(p), _need(p, 'name')),
    ('GET', '/v1/projects/state'): lambda e, p, c: dict(ok=True, state=e.state(F(p))),
    ('POST', '/v1/projects/snapshot'): lambda e, p, c: dict(ok=True, snapshot=e.snapshot(F(p), p.get('known'))),
    ('GET', '/v1/projects/timeline'): lambda e, p, c: dict(ok=True, **e.timeline(F(p), p.get('after'))),
    ('POST', '/v1/projects/talk'): lambda e, p, c: dict(ok=True, talk=e.talk(F(p), p.get('known'))),
    ('GET', '/v1/projects/goal'): lambda e, p, c: e.goal_card(F(p)),
    ('GET', '/v1/projects/files'): lambda e, p, c: dict(ok=True, **e.files_list(F(p), p.get('rel', ''), _int(p, 'offset', 0), _int(p, 'limit', 1000))),
    ('GET', '/v1/projects/exists'): lambda e, p, c: dict(ok=True, **e.files_exists(F(p), p.get('rel', ''))),
    ('GET', '/v1/projects/find'): lambda e, p, c: dict(ok=True, **e.files_find(F(p), p.get('query', ''), _int(p, 'limit', 40))),
    ('POST', '/v1/projects/refs'): lambda e, p, c: dict(ok=True, refs=e.refs(F(p), _need(p, 'texts', list))),
    ('GET', '/v1/projects/mobile/timeline'): lambda e, p, c: e.mobile_timeline(F(p), p.get('episode'), _float(p, 'wait', 0.0)),
    ('GET', '/v1/projects/mobile/previs'): lambda e, p, c: e.mobile_previs(F(p)),
    ('GET', '/v1/projects/lineage'): lambda e, p, c: e.asset_lineage(F(p), _need(p, 'rel')),
    ('GET', '/v1/bases'): lambda e, p, c: e.bases(_bool(p, 'fresh')),
    ('GET', '/v1/caps'): lambda e, p, c: dict(ok=True, caps=e.caps()),
    ('GET', '/v1/defaults'): lambda e, p, c: dict(ok=True, defaults=e.defaults()),
    ('POST', '/v1/defaults'): lambda e, p, c: dict(ok=True, defaults=e.defaults_set(_need(p, 'data', dict))),
    ('POST', '/v1/defaults/reset'): lambda e, p, c: dict(ok=True, defaults=e.defaults_reset()),
    ('GET', '/v1/presets'): lambda e, p, c: e.presets(),
    ('POST', '/v1/presets/apply'): lambda e, p, c: e.preset_apply(F(p), _need(p, 'role_id'), p.get('base'), p.get('model')),
    ('POST', '/v1/seats/add'): lambda e, p, c: dict(ok=True, **e.seat(F(p), 'add', None, p.get('base'), p.get('model'), p.get('title'), False, p.get('trade'), p.get('about'), _ro(p))),
    ('POST', '/v1/seats/set'): lambda e, p, c: dict(ok=True, **e.seat(F(p), 'set', _need(p, 'seat'), p.get('base'), p.get('model'), p.get('title'), _bool(p, 'stop'), p.get('trade'), p.get('about'), _ro(p))),
    ('POST', '/v1/seats/remove'): lambda e, p, c: dict(ok=True, **e.seat(F(p), 'remove', _need(p, 'seat'), stop=_bool(p, 'stop'))),
    ('POST', '/v1/projects/ask'): lambda e, p, c: e.ask(F(p), _need(p, 'text'), p.get('to') or 'viola', p.get('card')),
    ('POST', '/v1/projects/tell'): lambda e, p, c: e.tell(F(p), _need(p, 'text'), p.get('to') or 'viola'),
    ('POST', '/v1/projects/answer'): lambda e, p, c: e.answer(F(p), _int(p, 'question', None), _need(p, 'text'), p.get('to')),
    ('POST', '/v1/projects/cancel'): lambda e, p, c: e.cancel(F(p), p.get('seat') or '', p.get('by') or 'owner'),
    ('POST', '/v1/projects/resume'): lambda e, p, c: resume_now(e, F(p), p.get('to') or 'viola'),
    ('POST', '/v1/projects/waive'): lambda e, p, c: e.waive(F(p), _need(p, 'name'), p.get('reason') or '', **({'scope': _need(p, 'scope', dict)} if 'scope' in p else {})),
    ('POST', '/v1/projects/run'): _run,
    ('POST', '/v1/projects/answer_and_run'): _answer_and_run,
    ('GET', '/v1/checks'): lambda e, p, c: e.checks_workshop(F(p), 'list'),
    ('POST', '/v1/checks/toggle'): lambda e, p, c: e.checks_workshop(F(p), 'toggle', template_id=_need(p, 'template_id'), enabled=_need(p, 'enabled', bool)),
    ('POST', '/v1/checks/draft'): lambda e, p, c: e.checks_workshop(F(p), 'draft', title=_need(p, 'title'), rule=_need(p, 'rule')),
    ('POST', '/v1/checks/approve'): lambda e, p, c: e.checks_workshop(F(p), 'approve', version=_need(p, 'version')),
    ('GET', '/v1/profile'): lambda e, p, c: e.user_profile('list'),
    ('POST', '/v1/profile/approve'): lambda e, p, c: e.user_profile('approve', _int(p, 'item_id', None)),
    ('POST', '/v1/profile/reject'): lambda e, p, c: e.user_profile('reject', _int(p, 'item_id', None)),
    ('GET', '/v1/transcribe-mode'): lambda e, p, c: e.transcribe_mode(F(p)),
    ('POST', '/v1/transcribe-mode'): lambda e, p, c: e.transcribe_mode(F(p), _need(p, 'mode')),
    ('POST', '/v1/plugins/material'): lambda e, p, c: e.material(F(p), _args(p), p.get('mode'), _int(p, 'timeout', 180)),
    ('POST', '/v1/plugins/gen'): lambda e, p, c: e.gen(F(p), _args(p), _bool(p, 'execute'), _int(p, 'wait_timeout', 180)),
    ('POST', '/v1/plugins/assets'): lambda e, p, c: e.assets(F(p), _args(p), _int(p, 'timeout', 180)),
    ('POST', '/v1/plugins/usage'): lambda e, p, c: e.usage(_args(p), _int(p, 'timeout', 120)),
    ('POST', '/v1/plugins/run'): lambda e, p, c: e.plugin(_need(p, 'plugin'), F(p), _args(p), _int(p, 'timeout', 3600 if p.get('plugin') == 'anim' else 120)),
    ('POST', '/v1/shutdown'): _shutdown,
}


# 匿名用量统计：这几条是用户那一头说的话、点的事。run 的话在 headless/unattended.py 交出去的那一处记（活做没做完是另一回事），
# 新建项目在 engine 真建成的那一处记；头一次从这几条里带上一段说明
UNSEEN_HEADER = 'X-Creator-Unseen'   # 命令行写了 --quiet：回话不会印出来，说明带了也没人看得到
COUNTED = {f'/v1/projects/{x}' for x in ('ask', 'tell', 'run', 'answer', 'answer_and_run', 'cancel', 'init')}


def heard(engine, path, result):
    """交话、回答、叫停做成了，各记一笔。手机的话由窗口接走时，remote/server.py 也叫这一个。"""
    if path in ('/v1/projects/ask', '/v1/projects/tell', '/v1/projects/answer'):
        engine.said('answer' if path.endswith('answer') else 'say', result)
    elif path == '/v1/projects/cancel' and (not isinstance(result, dict) or result.get('status') in (None, 'stopped', 'stopping')):
        engine.did('stop')


def api_call(engine, method, path, params=None, ctx=None):
    """One API call in-process: the result (a JSON-able value), or the exception the route raised."""
    handler = ROUTES.get((method, path))
    if handler is None:
        if any(p == path for _, p in ROUTES):
            raise HttpError(405, '这个地址不接受这种请求。')
        raise HttpError(404, '没有这个地址。')
    result = handler(engine, whole_text(dict(params or {})), dict(ctx or {}))
    heard(engine, path, result)
    return result


LONE = re.compile('[\ud800-\udfff]')


def whole_text(value, depth=0):
    """`value` with every lone surrogate (half an emoji: a client that cut its text in the middle of a pair) made U+FFFD. Such a
    string cannot be written as UTF-8: handed on as it is, core's command died on it and the run ended in an error."""
    if isinstance(value, str):
        return LONE.sub('\ufffd', value)
    if depth > 50:
        return value
    if isinstance(value, dict):
        return {whole_text(k, depth + 1): whole_text(v, depth + 1) for k, v in value.items()}
    if isinstance(value, list):
        return [whole_text(v, depth + 1) for v in value]
    return value


def error_info(error):
    """(HTTP status, controlled code, words safe to show) for an error: never a stack trace, an absolute path or core's raw output.
    The code is what a client decides by (fence: a folder fence refused it, whatever the words say)."""
    if isinstance(error, HttpError):
        return error.code, error.kind, str(error)
    fence = fenced_words(error)
    if isinstance(error, NotFound):
        return 404, 'not_found', scrub(error) or '找不到。'
    if isinstance(error, PermissionError):
        return 403, 'forbidden', MEMBER_WHY if str(error) == MEMBER_WHY else '没有权限。'
    if isinstance(error, Conflict):
        return 409, 'conflict', scrub(error)
    if isinstance(error, TypeError):
        return 400, 'refused', '请求参数的类型不对。'
    if isinstance(error, (ValueError, KeyError)):
        text = str(error.args[0]) if isinstance(error, KeyError) and error.args else str(error)
        return 400, 'fence' if fence else 'refused', scrub(text, 1000) or '请求不对。'
    if isinstance(error, TimeoutError) or isinstance(error, _ib.CoreSlow):
        return 503, 'slow', scrub(error)
    if isinstance(error, _ib.CoreFailed):
        return 500, 'core_failed', _ib.CORE_FAILED.rstrip('：') + '。'
    if isinstance(error, RuntimeError):
        return 500, 'internal', scrub(error) or '内部错误。'
    return 500, 'internal', '内部错误。'


def status_of(error):
    """(HTTP status, words safe to show): see error_info."""
    code, _, text = error_info(error)
    return code, text


# ---- the state file: the address and token, readable by this user only ----

def _reparse_on_the_way(path):
    """The first folder from the drive root down to `path`'s parent that is a link or any reparse point (a junction), or None."""
    here = Path(os.path.abspath(path)).parent
    chain = [here, *here.parents]
    for folder in reversed(chain):
        if os.path.lexists(folder) and linked(folder) and not (sys.platform == 'darwin' and str(folder) in ('/tmp', '/var', '/etc')):   # 苹果系统自己的三个链接，只有系统改得了
            return folder
    return None


def _assert_safe_state_path(path):
    """The state file path itself and every folder above it, from the drive root down, are no links, and it is not a folder."""
    if linked(path) or (os.path.lexists(path) and not stat.S_ISREG(os.lstat(path).st_mode)):
        raise ValueError('状态文件的位置是链接、文件夹或别的东西，不写。')
    if _reparse_on_the_way(path) is not None or not path.parent.is_dir():
        raise ValueError('状态文件所在的文件夹（或它上面某一层）是链接或目录联接，或不存在，不写。')


def _prepare_state_path(path):
    """Create the missing folders of a state file path one by one, none of them allowed to be a link, and none of the existing ones
    above them either (checked from the drive root down)."""
    if _reparse_on_the_way(path) is not None:
        raise ValueError('状态文件所在的文件夹（或它上面某一层）是链接或目录联接，不写。')
    missing, here = [], path.parent
    while not os.path.lexists(here) and here != here.parent:
        missing.append(here)
        here = here.parent
    for folder in reversed(missing):
        try:
            folder.mkdir(mode=0o700)
        except FileExistsError:
            pass
        if linked(folder) or not folder.is_dir():
            raise ValueError('状态文件所在的文件夹是链接，不写。')
    _assert_safe_state_path(path)


def _win():
    from ctypes import wintypes as w
    k = ctypes.WinDLL('kernel32', use_last_error=True)
    k.CreateFileW.restype = w.HANDLE
    k.CreateFileW.argtypes = [w.LPCWSTR, w.DWORD, w.DWORD, ctypes.c_void_p, w.DWORD, w.DWORD, w.HANDLE]
    k.CloseHandle.argtypes = [w.HANDLE]
    k.SetFileInformationByHandle.argtypes = [w.HANDLE, ctypes.c_int, ctypes.c_void_p, w.DWORD]
    return k, w


def _create_private(temp):
    """A new file only this user can read or write (POSIX 0600; Windows: a protected DACL with this user alone, set as the file is
    created), opened for writing: the file descriptor."""
    if os.name != 'nt':
        fd = os.open(temp, os.O_CREAT | os.O_EXCL | os.O_WRONLY | getattr(os, 'O_NOFOLLOW', 0), 0o600)
        os.fchmod(fd, 0o600)
        return fd
    import msvcrt
    from ctypes import wintypes as w
    advapi = ctypes.WinDLL('advapi32', use_last_error=True)
    k = ctypes.WinDLL('kernel32', use_last_error=True)
    k.GetCurrentProcess.restype = w.HANDLE
    k.CloseHandle.argtypes = [w.HANDLE]
    k.LocalFree.argtypes = [ctypes.c_void_p]
    advapi.OpenProcessToken.argtypes = [w.HANDLE, w.DWORD, ctypes.POINTER(w.HANDLE)]
    advapi.GetTokenInformation.argtypes = [w.HANDLE, ctypes.c_int, ctypes.c_void_p, w.DWORD, ctypes.POINTER(w.DWORD)]
    advapi.ConvertSidToStringSidW.argtypes = [ctypes.c_void_p, ctypes.POINTER(w.LPWSTR)]
    advapi.ConvertStringSecurityDescriptorToSecurityDescriptorW.argtypes = [w.LPCWSTR, w.DWORD, ctypes.POINTER(ctypes.c_void_p), ctypes.c_void_p]
    k.CreateFileW.restype = w.HANDLE
    k.CreateFileW.argtypes = [w.LPCWSTR, w.DWORD, w.DWORD, ctypes.c_void_p, w.DWORD, w.DWORD, w.HANDLE]

    def fail(what):
        raise OSError(ctypes.get_last_error(), f'状态文件的权限没设好（{what}），不写口令。')
    token = w.HANDLE()
    if not advapi.OpenProcessToken(k.GetCurrentProcess(), 0x0008, ctypes.byref(token)):   # TOKEN_QUERY
        fail('OpenProcessToken')
    try:
        size = w.DWORD()
        advapi.GetTokenInformation(token, 1, None, 0, ctypes.byref(size))   # TokenUser
        buffer = ctypes.create_string_buffer(max(size.value, 1))
        if not advapi.GetTokenInformation(token, 1, buffer, size, ctypes.byref(size)):
            fail('GetTokenInformation')
        sid = ctypes.cast(buffer, ctypes.POINTER(ctypes.c_void_p))[0]   # TOKEN_USER.User.Sid
        text = w.LPWSTR()
        if not advapi.ConvertSidToStringSidW(sid, ctypes.byref(text)):
            fail('ConvertSidToStringSidW')
        try:
            sddl = f'D:P(A;;FA;;;{text.value})'
        finally:
            k.LocalFree(text)
    finally:
        k.CloseHandle(token)
    descriptor = ctypes.c_void_p()
    if not advapi.ConvertStringSecurityDescriptorToSecurityDescriptorW(sddl, 1, ctypes.byref(descriptor), None):
        fail('ConvertStringSecurityDescriptorToSecurityDescriptorW')

    class SECURITY_ATTRIBUTES(ctypes.Structure):
        _fields_ = [('length', w.DWORD), ('descriptor', ctypes.c_void_p), ('inherit', w.BOOL)]
    try:
        attributes = SECURITY_ATTRIBUTES(ctypes.sizeof(SECURITY_ATTRIBUTES), descriptor, False)
        # GENERIC_WRITE, no sharing, CREATE_NEW (never an existing file or link), FILE_ATTRIBUTE_NORMAL | FILE_FLAG_OPEN_REPARSE_POINT
        handle = k.CreateFileW(str(temp), 0x40000000, 0, ctypes.byref(attributes), 1, 0x80 | 0x00200000, None)
        if not handle or handle == w.HANDLE(-1).value:
            fail('CreateFileW')
    finally:
        k.LocalFree(descriptor)
    try:
        return msvcrt.open_osfhandle(handle, os.O_WRONLY)
    except BaseException:
        k.CloseHandle(handle)
        raise


def write_state_file(path, data):
    """Written atomically into a file only this user can read (it holds the token), never through a link anywhere on the way: the
    identity (st_dev, st_ino) taken from the handle the file was created with, checked again at the path once it is in place (and
    the folder it went into is the same folder before and after)."""
    path = Path(path)
    _prepare_state_path(path)
    folder_before = os.lstat(path.parent)
    temp = path.with_name(f'{path.name}.{secrets.token_hex(8)}.part')
    fd = _create_private(temp)
    try:
        with os.fdopen(fd, 'w', encoding='utf-8') as f:
            json.dump(data, f, ensure_ascii=False, indent=1)
            f.flush()
            made = os.fstat(f.fileno())
        mine = (made.st_dev, made.st_ino)
        _assert_safe_state_path(path)   # nothing was swapped for a link while the file was written
        if not os.path.samestat(folder_before, os.lstat(path.parent)):
            raise ValueError('状态文件所在的文件夹在写的时候被换掉了，不写。')
        os.replace(temp, path)
        st = os.lstat(path)
        if linked(path) or not stat.S_ISREG(st.st_mode) or (st.st_dev, st.st_ino) != mine:
            raise ValueError('状态文件刚写好就被换掉了。')
        return mine
    except BaseException:
        Path(temp).unlink(missing_ok=True)
        raise


def _read_handle(fd, limit):
    chunks, total = [], 0
    while total <= limit:
        chunk = os.read(fd, 65536)
        if not chunk:
            break
        chunks.append(chunk)
        total += len(chunk)
    return b''.join(chunks)


def remove_own_file(path, ident, check, limit=100_000):
    """Remove the file at `path` only when it is still the very object `ident` names and its content passes `check(data)`. On Windows
    the identity, the content and the delete all go through one handle opened without following links (FileDispositionInfo on that
    handle), so a file swapped in at the same path is never the one removed. True when removed."""
    path = Path(path)
    if os.name != 'nt':
        try:
            fd = os.open(path, os.O_RDONLY | getattr(os, 'O_NOFOLLOW', 0))
        except OSError:
            return False
        try:
            st = os.fstat(fd)
            if (st.st_dev, st.st_ino) != tuple(ident) or not stat.S_ISREG(st.st_mode) or st.st_size > limit or not check(_read_handle(fd, limit)):
                return False
            if not os.path.samestat(st, os.lstat(path)):
                return False
            path.unlink()
            return True
        finally:
            os.close(fd)
    import msvcrt
    k, w = _win()
    # GENERIC_READ | DELETE; share read, write and delete; OPEN_EXISTING; FILE_FLAG_OPEN_REPARSE_POINT | FILE_FLAG_BACKUP_SEMANTICS
    handle = k.CreateFileW(str(path), 0x80000000 | 0x00010000, 0x7, None, 3, 0x00200000 | 0x02000000, None)
    if not handle or handle == w.HANDLE(-1).value:
        return False
    try:
        fd = msvcrt.open_osfhandle(handle, os.O_RDONLY)
    except BaseException:
        k.CloseHandle(handle)
        return False
    try:
        st = os.fstat(fd)
        if (st.st_dev, st.st_ino) != tuple(ident) or not stat.S_ISREG(st.st_mode) or getattr(st, 'st_file_attributes', 0) & 0x400:
            return False
        if st.st_size > limit or not check(_read_handle(fd, limit)):
            return False
        flag = ctypes.c_ubyte(1)   # FILE_DISPOSITION_INFO.DeleteFile = TRUE, on this handle only
        return bool(k.SetFileInformationByHandle(msvcrt.get_osfhandle(fd), 4, ctypes.byref(flag), 1))
    finally:
        os.close(fd)


def state_file_owner(path):
    """(pid, alive) of the server a state file names: alive only when that process still runs and is the one created at the time
    written down. (None, False) when the file cannot be read."""
    try:
        if linked(path):
            return None, False
        data = json.loads(Path(path).read_text(encoding='utf-8'))
    except (OSError, ValueError):
        return None, False
    if not isinstance(data, dict) or not isinstance(data.get('pid'), int):
        return None, False
    return data['pid'], same_process(data['pid'], data.get('pid_started'))


_STATE_CLAIMS = {}
_STATE_CLAIMS_LOCK = threading.Lock()


def _claim_state(path):
    """Hold an OS lock until the last local server using this path finishes cleanup."""
    lock = path.with_name(path.name + '.lock')
    key = os.getpid(), os.path.normcase(str(lock))
    with _STATE_CLAIMS_LOCK:
        _prepare_state_path(lock)
        if key in _STATE_CLAIMS:
            _STATE_CLAIMS[key][1] += 1
            return key
        if os.name == 'nt':
            import msvcrt
            k, w = _win()
            # Deny deletion/rename while locked. Open the leaf itself, even if replaced by a reparse point.
            handle = k.CreateFileW(str(lock), 0xc0000000, 3, None, 4, 0x00200080, None)
            if handle == w.HANDLE(-1).value:
                raise ctypes.WinError(ctypes.get_last_error())
            try:
                fd = msvcrt.open_osfhandle(handle, os.O_RDWR)
            except BaseException:
                k.CloseHandle(handle)
                raise
        else:
            import fcntl
            fd = os.open(lock, os.O_RDWR | os.O_CREAT | os.O_NOFOLLOW, 0o600)
        try:
            _assert_safe_state_path(lock)
            st = os.fstat(fd)
            if st.st_nlink != 1 or not os.path.samestat(st, os.lstat(lock)):
                raise ValueError('状态文件的锁刚被换过，无法启动。')
            try:
                if os.name == 'nt':
                    msvcrt.locking(fd, msvcrt.LK_NBLCK, 1)
                else:
                    fcntl.flock(fd, fcntl.LOCK_EX | fcntl.LOCK_NB)
            except OSError as error:
                raise ValueError('这个状态文件已被一个运行中的服务认领。') from error
        except BaseException:
            os.close(fd)
            raise
        _STATE_CLAIMS[key] = [fd, 1]
        return key


def _release_state(key):
    if key is None:
        return
    with _STATE_CLAIMS_LOCK:
        claim = _STATE_CLAIMS[key]
        claim[1] -= 1
        if not claim[1]:
            os.close(claim[0])
            del _STATE_CLAIMS[key]


def _drain_after_reply(connection, deadline, remaining):
    # Half-close before draining so the client receives the response even with unread input.
    try:
        connection.shutdown(socket.SHUT_WR)
        while remaining and (left := deadline - time.monotonic()) > 0:
            connection.settimeout(left)
            chunk = connection.recv(min(65536, remaining))
            if not chunk:
                return
            remaining -= len(chunk)
    except OSError:
        pass


def _server_class(host):
    family = socket.AF_INET6 if ':' in host.strip('[]') else socket.AF_INET

    class _Server(ThreadingHTTPServer):
        daemon_threads = True
        block_on_close = False   # server_close never waits on a stalled client; open connections are closed instead
        allow_reuse_address = sys.platform == 'darwin'   # 苹果上关掉再开，端口要等一分钟才让用；Windows 上开着它会和别人抢同一个端口
        address_family = family

        def __init__(self, *args, **kwargs):
            self.slots = threading.BoundedSemaphore(MAX_CONNECTIONS)
            self.workers = threading.BoundedSemaphore(MAX_WORKERS)
            self.open_sockets, self.open_lock = set(), threading.Lock()
            self.active = 0   # requests between authentication and their answer
            super().__init__(*args, **kwargs)

        def process_request(self, request, client_address):
            if not self.slots.acquire(blocking=False):   # full: a short 503 within BUSY_BUDGET, never a thread, never a long write
                try:
                    deadline = time.monotonic() + BUSY_BUDGET
                    request.settimeout(BUSY_BUDGET)
                    body = json.dumps(dict(ok=False, code='busy', error='服务正忙，稍后再试。'), ensure_ascii=False).encode('utf-8')
                    request.sendall(b'HTTP/1.1 503 Service Unavailable\r\nContent-Type: application/json; charset=utf-8\r\nConnection: close\r\n'
                                 + f'Content-Length: {len(body)}\r\n\r\n'.encode('ascii') + body)
                    _drain_after_reply(request, deadline, 65536)
                except OSError:
                    pass
                self.shutdown_request(request)
                return
            with self.open_lock:
                self.open_sockets.add(request)
            try:
                super().process_request(request, client_address)
            except BaseException:
                self._forget(request)
                raise

        def process_request_thread(self, request, client_address):
            try:
                super().process_request_thread(request, client_address)
            finally:
                self._forget(request)

        def _forget(self, request):
            with self.open_lock:
                held = request in self.open_sockets
                self.open_sockets.discard(request)
            if held:
                self.slots.release()

        def close_connections(self, grace=1.5):
            """Close what is still connected once the handlers had `grace` seconds to finish (an answer being written, an event
            stream noticing the stop)."""
            end = time.monotonic() + grace
            while time.monotonic() < end:
                with self.open_lock:
                    if not self.open_sockets:
                        return
                time.sleep(0.05)
            with self.open_lock:
                sockets = list(self.open_sockets)
            for s in sockets:
                try:
                    s.shutdown(socket.SHUT_RDWR)
                except OSError:
                    pass

        def handle_error(self, request, client_address):
            pass   # a dropped connection is not news; nothing about it goes to the console

    return _Server


class DeadlineReader:
    """The request's reading side with an absolute deadline: every read recomputes the time left and gives the socket only that much,
    so a client that trickles a byte at a time cannot stretch a request past it. Only readline and read are offered (what the stdlib
    parser and the body reader use)."""

    def __init__(self, sock):
        self.sock, self.buffer, self.deadline = sock, b'', time.monotonic() + HEADER_SECONDS

    def start(self, seconds):
        self.deadline = time.monotonic() + seconds

    def _fill(self):
        left = self.deadline - time.monotonic()
        if left <= 0:
            raise TimeoutError('请求没有按时发完。')
        self.sock.settimeout(left)
        try:
            chunk = self.sock.recv(65536)
        finally:
            try:
                self.sock.settimeout(REQUEST_TIMEOUT)
            except OSError:
                pass
        if chunk:
            self.buffer += chunk
        return bool(chunk)

    def readline(self, limit=-1):
        while b'\n' not in self.buffer and (limit < 0 or len(self.buffer) < limit):
            if not self._fill():
                break
        end = self.buffer.find(b'\n') + 1 or len(self.buffer)
        if limit >= 0:
            end = min(end, limit)
        line, self.buffer = self.buffer[:end], self.buffer[end:]
        return line

    def read(self, size=-1):
        while size < 0 or len(self.buffer) < size:
            if not self._fill():
                break
        size = len(self.buffer) if size < 0 else size
        data, self.buffer = self.buffer[:size], self.buffer[size:]
        return data

    def close(self):
        self.buffer = b''


def _body_seconds(length):
    return min(BODY_SECONDS, 5.0 + length / 100_000)


def _authorities(host, port, public_host=None):
    """Host header values that name this server: every loopback spelling when bound to loopback, the published name when bound to a
    wildcard, else the bound host itself (the port may be left out when it is 80)."""
    names = ['127.0.0.1', 'localhost', '[::1]'] if is_loopback(host) else []
    for name in ([public_host] if public_host else [host]):
        try:
            ip = ipaddress.ip_address(name.strip('[]'))
            names.append(f'[{ip.compressed}]' if ip.version == 6 else ip.compressed)
        except ValueError:
            names.append(name.lower())
    out = {f'{n}:{port}' for n in names}
    if port == 80:
        out |= set(names)
    return {a.lower() for a in out}


class HeadlessServer:
    def __init__(self, engine=None, host='127.0.0.1', port=0, token=None, state_file=None, allow_non_loopback=False, real=None, user_dir=None,
                 public_host=None, telemetry='on', users=False):
        assert_owner_caller()
        given = token if isinstance(token, str) and token.strip() else None
        if allow_non_loopback and not is_loopback(host) and not given:
            raise ValueError('对外监听必须用你自己给的口令（--token、--token-file 或 CREATOR_HEADLESS_TOKEN），不用自动生成的。')
        self.token = given or secrets.token_urlsafe(32)
        self.host = check_host(host, allow_non_loopback, given or '')
        if self.host.strip('[]') in WILDCARD and not (isinstance(public_host, str) and public_host.strip()):
            raise ValueError('监听所有网卡（0.0.0.0 或 ::）时要用 --public-host 写明别人用哪个地址访问这台机器。')
        self.public_host = public_host.strip() if isinstance(public_host, str) and public_host.strip() else None
        self.state_file = Path(os.path.abspath(state_file)) if state_file else None   # never resolved: a link at the path is refused, not followed
        self._state_claim = None
        if self.state_file is not None:
            if self.state_file.is_dir():
                raise ValueError('状态文件的位置是一个文件夹。')
            if linked(self.state_file) or _reparse_on_the_way(self.state_file):
                raise ValueError('状态文件的位置是链接，不写。')
        self.instance_id = secrets.token_hex(16)
        self._state_identity = None
        self.stopping = threading.Event()
        self._thread, self._stopped, self._cleanup_lock = None, threading.Event(), threading.Lock()
        self._loop_started = threading.Event()
        self.last_shutdown = None
        self.pre_route = None   # (method, path, params, usual) -> result: a wrapper's say before the route table (headless/agent_host.py)
        try:
            if self.state_file is not None:
                self._state_claim = _claim_state(self.state_file)
                pid, alive = state_file_owner(self.state_file)
                if alive and pid != os.getpid():
                    raise ValueError(f'这个状态文件属于一个还在运行的服务（进程 {pid}），换一个状态文件，或先关掉那个服务。')
            self.engine = engine or HeadlessEngine(real=real, user_dir=user_dir, telemetry=telemetry, users=users)
            try:
                self.httpd = _server_class(self.host)((self.host.strip('[]'), int(port)), self._handler())
            except OSError as error:   # said as the system's own words before (on an English Windows: English)
                code = getattr(error, 'winerror', None) or error.errno
                if code in (10048, errno.EADDRINUSE):
                    raise ValueError(f'端口 {port} 已经被别的程序占着：换一个端口，或写 0 让软件自己找一个空着的。') from None
                if code in (10013, errno.EACCES):
                    raise ValueError(f'这台电脑不让用端口 {port}（被系统保留，或没有权限）：换一个端口，或写 0 让软件自己找一个空着的。') from None
                raise
        except BaseException:
            _release_state(self._state_claim)
            raise
        self.port = self.httpd.server_address[1]
        shown_host = self.public_host or self.host
        shown = f'[{shown_host.strip("[]")}]' if ':' in shown_host else shown_host
        self.base_url = f'http://{shown}:{self.port}'
        self.started_at = time.time()
        self.allowed_hosts = _authorities(self.host, self.port, self.public_host)
        self.allowed_origins = {f'http://{h}' for h in self.allowed_hosts}

    def info(self):
        return dict(pid=os.getpid(), pid_started=process_started(os.getpid()), instance_id=self.instance_id, host=self.host, port=self.port,
                    base_url=self.base_url, token=self.token, started_at=self.started_at, mode='real' if self.engine.real else 'fake',
                    telemetry='on' if self.engine.telemetry else 'off', version=VERSION)

    def start(self):
        """Serve on a background thread (tests, embedding). A start that fails closes the socket and removes what it wrote."""
        try:
            self._write_state()
            self._thread = threading.Thread(target=self._serve, name='headless-http', daemon=True)
            self._thread.start()
        except BaseException:
            self._cleanup(True)
            raise
        return self

    def serve_forever(self):
        """Serve on this thread until shutdown() (from a request or another thread) or Ctrl+C."""
        try:
            self._write_state()
        except BaseException:
            self._cleanup(True)
            raise
        try:
            self._serve()
        except KeyboardInterrupt:
            self.stopping.set()
            self._cleanup(True)

    def _serve(self):
        try:
            if not self.stopping.is_set():
                self._loop_started.set()
                timers.start(self.engine, self.stopping)   # 用户定的定时事项，到点就做（plugins/timer）
                self.httpd.serve_forever(poll_interval=0.2)
        finally:
            self._cleanup(getattr(self, '_stop_jobs', True))

    def _write_state(self):
        if self.state_file:
            self._state_identity = write_state_file(self.state_file, self.info())

    def shutdown(self, stop_jobs=True, wait=True):
        """Stop serving and close the engine; with wait, the engine's own result of that (ok, problems, still_open)."""
        self._stop_jobs = stop_jobs
        self.stopping.set()
        if self._loop_started.is_set():
            self.httpd.shutdown()   # only a loop that runs is waited for (the stdlib would wait forever otherwise)
        else:
            self._cleanup(stop_jobs)
        self.httpd.close_connections()
        if wait and self._thread and self._thread is not threading.current_thread():
            self._thread.join(30)
        if wait:
            self._stopped.wait(60)
        return self.last_shutdown

    def shutdown_async(self, stop_jobs=True):
        threading.Thread(target=self.shutdown, args=(stop_jobs, False), name='headless-shutdown', daemon=True).start()

    def _cleanup(self, stop_jobs):
        with self._cleanup_lock:
            if self._stopped.is_set():
                return
            try:
                try:
                    self.httpd.server_close()
                    self.httpd.close_connections()
                finally:
                    try:
                        self.last_shutdown = self.engine.shutdown(stop_jobs)
                    except Exception as error:
                        self.last_shutdown = dict(ok=False, problems=[status_of(error)[1]], still_open=[])
                    self._record_shutdown()
            finally:
                try:
                    self._remove_state_file()
                except (OSError, ValueError):
                    pass
                _release_state(self._state_claim)
                self._state_claim = None
                self._stopped.set()

    def _record_shutdown(self):
        """The engine's own word on the last shutdown, next to the state file (no token in it), for whoever asks afterwards."""
        if self.state_file is None or self.last_shutdown is None:
            return
        try:
            write_state_file(self.state_file.with_name(LAST_SHUTDOWN), dict(self.last_shutdown, pid=os.getpid(), instance_id=self.instance_id,
                                                                             at=time.time()))
        except (OSError, ValueError):
            pass

    def _remove_state_file(self):
        """Remove the state file only when it is still the very file this server wrote: the same object (identity), its own pid and
        instance id inside, checked and deleted through one handle."""
        if self.state_file is None or self._state_identity is None:
            return

        def mine(data):
            try:
                value = json.loads(data.decode('utf-8'))
            except ValueError:
                return False
            return isinstance(value, dict) and value.get('pid') == os.getpid() and value.get('instance_id') == self.instance_id
        remove_own_file(self.state_file, self._state_identity, mine)

    def _handler(self):
        server = self

        class Handler(BaseHTTPRequestHandler):
            protocol_version = 'HTTP/1.1'
            server_version = 'creator-headless'
            sys_version = ''
            timeout = REQUEST_TIMEOUT   # every write

            def setup(self):
                super().setup()
                self.rfile = DeadlineReader(self.connection)

            def handle_one_request(self):
                self.rfile.start(HEADER_SECONDS)   # request line and headers: one deadline, whatever trickles in
                try:
                    super().handle_one_request()
                except TimeoutError:
                    self.close_connection = True

            def log_message(self, format, *args):
                pass   # never log requests: nothing about a caller or its token reaches a log

            def _send(self, code, value, close=False):
                body = json.dumps(value, ensure_ascii=False).encode('utf-8')
                self.send_response(code)
                self.send_header('Content-Type', 'application/json; charset=utf-8')
                self.send_header('Content-Length', str(len(body)))
                self.send_header('Cache-Control', 'no-store')
                self.send_header('X-Content-Type-Options', 'nosniff')
                if close:
                    self.send_header('Connection', 'close')
                    self.close_connection = True
                self.end_headers()
                if self.command != 'HEAD':
                    self.wfile.write(body)

            def _fail(self, code, message, kind=None, close=False):
                self._send(code, dict(ok=False, code=kind or f'http_{code}', error=message), close or code in CLOSING_CODES)

            def _framing(self, method):
                for name in SINGLE_HEADERS:
                    if len(self.headers.get_all(name) or []) > 1:
                        raise HttpError(400, f'请求头 {name} 只能有一个。')
                if 'transfer-encoding' in (k.lower() for k in self.headers.keys()):
                    raise HttpError(400, '不支持分块上传，请写 Content-Length。')
                raw = self.headers.get('Content-Length')
                if raw is not None and not (raw.isascii() and raw.isdigit()):
                    raise HttpError(400, 'Content-Length 不对。')
                if raw is not None and len(raw.lstrip('0')) > MAX_LENGTH_DIGITS:
                    raise HttpError(413, '请求太大（最多 2 MiB）。')
                if method in ('GET', 'HEAD') and raw is not None and raw.strip('0') != '':
                    raise HttpError(400, 'GET 请求不能带请求体。')

            def _guard(self):
                host = (self.headers.get('Host') or '').strip().lower()
                if host not in server.allowed_hosts:
                    raise HttpError(403, '这个地址不对（Host 不是本服务）。')
                origin = self.headers.get('Origin')
                if origin is not None and origin.strip().lower() not in server.allowed_origins:
                    raise HttpError(403, '不接受别的网页发来的请求。')
                given = self.headers.get('Authorization') or ''
                scheme, _, value = given.partition(' ')
                if scheme.lower() != 'bearer' or not secrets.compare_digest(value.strip().encode('utf-8'), server.token.encode('utf-8')):
                    raise HttpError(401, '要带上正确的口令（Authorization: Bearer）。')
                expected = self.headers.get(MODE_HEADER)
                if expected is not None:
                    mine = 'real' if server.engine.real else 'fake'
                    if expected.strip().lower() not in ('fake', 'real'):
                        raise HttpError(400, f'{MODE_HEADER} 只能是 fake 或 real。')
                    if expected.strip().lower() != mine:
                        raise HttpError(409, f'模式不一致：当前服务是 {mine} 模式。')

            def _known(self, method):
                path = urlsplit(self.path).path
                if method == 'GET' and path == '/v1/events':
                    return
                if (method, path) not in ROUTES:
                    raise HttpError(405 if any(p == path for _, p in ROUTES) else 404, '没有这个地址。')

            def handle_expect_100(self):
                """100 Continue only for a request that may go on: framing, Host, Origin, token, mode and route all checked first."""
                try:
                    self._framing(self.command)
                    self._guard()
                    self._known(self.command)
                    if (self.headers.get('Expect') or '').strip().lower() != '100-continue':
                        raise HttpError(417, '只认 Expect: 100-continue。')
                    raw = self.headers.get('Content-Length')
                    if raw is not None and int(raw) > MAX_BODY_BYTES:
                        raise HttpError(413, '请求太大（最多 2 MiB）。')
                except HttpError as error:
                    self._fail(error.code, str(error), error.kind)
                    return False
                return super().handle_expect_100()

            def _body(self):
                raw = self.headers.get('Content-Length')
                length = int(raw) if raw is not None else 0
                if length > MAX_BODY_BYTES:
                    raise HttpError(413, '请求太大（最多 2 MiB）。')   # answered at once; _linger then reads off what still arrives
                if length == 0:
                    return {}
                kind = (self.headers.get('Content-Type') or '').split(';')[0].strip().lower()
                if kind != 'application/json':
                    raise HttpError(400, '请求体要是 application/json。')
                self.rfile.start(_body_seconds(length))
                try:
                    data = self.rfile.read(length)
                except (TimeoutError, socket.timeout):
                    raise HttpError(408, '请求体没有按时发完。') from None
                if len(data) != length:
                    raise HttpError(400, '请求体比 Content-Length 短。')
                try:
                    value = json.loads(data.decode('utf-8'))
                except (UnicodeDecodeError, ValueError, RecursionError):   # nested thousands deep: a bad request, not a fault
                    raise HttpError(400, '请求体不是合法的 JSON。') from None
                if not isinstance(value, dict):
                    raise HttpError(400, '请求体要是一个 JSON 对象。')
                return value

            def _linger(self):
                try:
                    self.wfile.flush()
                except OSError:
                    return
                _drain_after_reply(self.connection, time.monotonic() + DRAIN_SECONDS, DRAIN_BYTES)

            def _route(self, method):
                working = False
                not_user = NOT_USER.set(self.headers.get(NOT_USER_HEADER) is not None)
                try:
                    parts = urlsplit(self.path)
                    self._framing(method)
                    self._guard()
                    if not server.httpd.workers.acquire(blocking=False):   # a work slot only once the caller is known
                        raise HttpError(503, '服务正忙，稍后再试。', 'busy')
                    working = True
                    with server.httpd.open_lock:
                        server.httpd.active += 1
                    if method == 'POST':
                        params = self._body()
                    else:
                        params = {k: v[-1] for k, v in parse_qs(parts.query, keep_blank_values=True).items()}
                    if method == 'GET' and parts.path == '/v1/events':
                        return self._events(params)
                    if server.stopping.is_set():
                        raise HttpError(503, '服务正在关闭。')
                    with server.httpd.open_lock:
                        others = server.httpd.active - 1
                    usual = lambda: api_call(server.engine, method, parts.path, params, dict(shutdown=server.shutdown_async, pending=others))   # noqa: E731
                    result = server.pre_route(method, parts.path, params, usual) if server.pre_route else usual()   # headless/agent_host.py puts the window in front
                    if parts.path in COUNTED and isinstance(result, dict) and server.engine.came_from and not self.headers.get(UNSEEN_HEADER) and (told := server.engine.telemetry_notice()):
                        result = dict(result, telemetry_notice=told)   # 头一次从这里用：带上一段说明，请那一头转告用户
                    self._send(200, result if isinstance(result, dict) else dict(ok=True, result=result))
                except HttpError as error:
                    self._fail(error.code, str(error), error.kind)
                    if error.code == 413:
                        self._linger()
                except Exception as error:
                    code, kind, text = error_info(error)
                    self._fail(code, text, kind)
                finally:
                    NOT_USER.reset(not_user)   # this thread goes on with the connection's next request
                    if working:
                        with server.httpd.open_lock:
                            server.httpd.active -= 1
                        server.httpd.workers.release()

            def do_GET(self):
                self._route('GET')

            def do_POST(self):
                self._route('POST')

            def do_PUT(self):
                self._fail(405, '不接受这种请求。', close=True)

            do_DELETE = do_PATCH = do_OPTIONS = do_HEAD = do_PUT

            def _events(self, params):
                folder = params.get('folder')
                feed = server.engine.subscribe(normalize_folder(folder) if folder else None)
                with server.httpd.open_lock:
                    server.httpd.active -= 1   # a stream is not a request waiting for its answer (a shutdown keeping jobs does not wait for it)
                try:
                    self.send_response(200)
                    self.send_header('Content-Type', 'text/event-stream; charset=utf-8')
                    self.send_header('Cache-Control', 'no-cache')
                    self.send_header('X-Accel-Buffering', 'no')
                    self.send_header('Connection', 'close')
                    self.close_connection = True
                    self.end_headers()
                    self.wfile.write(b': connected\n\n')
                    self.wfile.flush()
                    last = news = time.monotonic()
                    dropped = 0
                    while not server.stopping.is_set():
                        try:
                            item = feed.get(timeout=0.5)
                        except queue.Empty:
                            now = time.monotonic()
                            if now - news >= SSE_IDLE_MAX:
                                break   # nothing but heartbeats for hours: let the reader reconnect
                            if now - last >= PING_SECONDS:
                                self.wfile.write(b': ping\n\n')   # a failed write ends the stream (and unsubscribes) at once
                                self.wfile.flush()
                                last = now
                            continue
                        if feed.dropped != dropped:
                            dropped = feed.dropped
                            note = json.dumps(dict(dropped=dropped), ensure_ascii=False)
                            self.wfile.write(f'event: overflow\ndata: {note}\n\n'.encode('utf-8'))
                        data = json.dumps(item, ensure_ascii=False)
                        self.wfile.write(f'id: {item["seq"]}\nevent: {item["type"]}\ndata: {data}\n\n'.encode('utf-8'))
                        self.wfile.flush()
                        last = news = time.monotonic()
                except (BrokenPipeError, ConnectionResetError, ConnectionAbortedError, OSError):
                    pass   # a reader that went away, or one too slow to take a write within REQUEST_TIMEOUT
                finally:
                    with server.httpd.open_lock:
                        server.httpd.active += 1   # balanced by _route's finally
                    server.engine.unsubscribe(feed)

        return Handler


__all__ = ['HeadlessServer', 'ROUTES', 'api_call', 'status_of', 'error_info', 'check_host', 'write_state_file', 'remove_own_file', 'scrub', 'HttpError',
           'state_file_owner']
