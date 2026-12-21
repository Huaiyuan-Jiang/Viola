"""The window's half of programs that speak ACP (core/bases/acp.py): the user's sheets, their secrets in the Windows credential vault, and the
user's confirmation of each command line. tools/runtime_boot.py install() puts in the layer here, so a member on acp-<id> can read the vault.

    python -B -m tools.acp_seats   one line of JSON on stdin: {"op": ..., "payload": {...}}
    answers one line: {"ok": true, "value": ...} or {"ok": false, "error": "<one sentence for the user>"}

Ops: list; save {sheet}; remove {id}; confirm {id, fingerprint}; revoke {id}; set-secret {id, name, value}; clear-secret {id, name};
try {id} (starts it, asks only `initialize`, stops it: no model is called). A secret comes in on stdin only and never goes back out.
Confirming takes the fingerprint the window showed with the command line and is kept only when it is still the one computed now.
"""
from contextlib import suppress
import hashlib
import json
import os
import subprocess
import sys
import threading
import tempfile
import time
from pathlib import Path

from core import bases
from core.bases import acp
from core.bases.base import Stop, user_dir, user_file
from tools.key_helper import Vault

SCOPE = 'acp'
HIDE = getattr(subprocess, 'CREATE_NO_WINDOW', 0)
VAULT = None   # tests put a memory vault here


def vault():
    return VAULT or Vault(SCOPE)


def slot(sheet_id, name):
    return f'{sheet_id}--{hashlib.sha256(name.encode("utf-8")).hexdigest()[:12]}'


def ok_slot(sheet_id):
    return f'{sheet_id}--ok'


class Keyed(acp.Acp):
    def confirmed(self, print_):
        try:
            return vault().read(ok_slot(self.sheet['id'])) == print_
        except (OSError, ValueError):
            return False

    def secret_values(self):
        got = {}
        for name in self.sheet.get('secrets', {}):
            try:
                value = vault().read(slot(self.sheet['id'], name))
            except (OSError, ValueError):
                value = None
            if value:
                got[name] = value
        return got


def keyed(name, sheet, problem, mine):
    return type(f'Acp_{name[4:].replace("-", "_")}', (Keyed,), dict(name=name, title=str(sheet.get('title') or name), sheet=sheet, problem=problem, mine=mine))


def install():
    acp.LAYER = keyed
    acp._made.clear()
    if acp.made not in bases.ALL.sources:
        bases.ALL.provide(acp.made)


TRIED = '试过.json'   # in the sheets' folder: {id: fingerprint} of each one tried and answered, the guide lists only those (not a sheet: no id is spelled so)


def tried():
    try:
        got = user_file(f'{acp.MINE}/{TRIED}', {})
    except Stop:
        return {}
    return got if isinstance(got, dict) else {}


def mark_tried(sheet_id, print_):
    got = {k: v for k, v in tried().items() if isinstance(k, str) and isinstance(v, str)}
    got[sheet_id] = print_
    folder = user_dir() / acp.MINE
    folder.mkdir(parents=True, exist_ok=True)
    tmp = folder / f'.{TRIED}.{os.getpid()}.tmp'
    tmp.write_text(json.dumps(got, ensure_ascii=False), encoding='utf-8')
    os.replace(tmp, folder / TRIED)


def shown(launch):
    return subprocess.list2cmdline(launch) if launch else ''


def row(sheet_id, sheet, problem, mine):
    base = keyed(f'acp-{sheet_id}', sheet, problem, mine)()
    print_, launch, found = '', None, None
    if not problem:
        found = acp.find(sheet['program'])
        try:
            print_, launch = acp.fingerprint(sheet)
        except Stop as why:
            problem = str(why)
    have = base.secret_values() if not problem else {}
    usable, why = base.usable()
    return dict(id=sheet_id, base=f'acp-{sheet_id}', title=base.title, mine=mine, problem=problem, program=sheet.get('program'), found=found,
                command=shown(launch), argv=launch or [], fingerprint=print_, confirmed=bool(print_) and base.confirmed(print_), env=sheet.get('env', {}),
                tried=bool(print_) and tried().get(sheet_id) == print_,
                secrets=[dict(name=k, label=v, has=k in have) for k, v in (sheet.get('secrets') or {}).items()],
                usable=usable is not False, why='' if usable is not False else why, homepage=sheet.get('homepage') or '', install=sheet.get('install') or '')


def listing():
    return [row(k, *v) for k, v in acp.sheets().items() if v[2] or v[1] or acp.find(v[0].get('program', ''))]


def one(sheet_id):
    got = acp.sheets().get(sheet_id) if isinstance(sheet_id, str) else None
    if got is None:
        raise ValueError('没有这个接入单。')
    return got


def save(sheet):
    owner_only()
    if why := acp.check(sheet):
        raise ValueError(f'接入单有问题：{why}。')
    folder = user_dir() / acp.MINE
    folder.mkdir(parents=True, exist_ok=True)
    tmp = folder / f'.{sheet["id"]}.{os.getpid()}.tmp'
    tmp.write_text(json.dumps(sheet, ensure_ascii=False, indent=2), encoding='utf-8')
    os.replace(tmp, folder / f'{sheet["id"]}.json')
    acp._made.clear()
    return row(sheet['id'], *one(sheet['id']))


def remove(sheet_id):
    owner_only()
    sheet, _, mine = one(sheet_id)
    if not mine:
        raise ValueError('这是软件自带的接入单，删不了；不想用就别确认它。')
    for name in sheet.get('secrets', {}) if isinstance(sheet.get('secrets'), dict) else {}:
        vault().delete(slot(sheet_id, name))
    vault().delete(ok_slot(sheet_id))
    (user_dir() / acp.MINE / f'{sheet_id}.json').unlink(missing_ok=True)
    acp._made.clear()
    return True


def confirm(sheet_id, seen):
    owner_only()
    sheet, problem, _ = one(sheet_id)
    if problem:
        raise ValueError(f'接入单有问题：{problem}。')
    print_, launch = acp.fingerprint(sheet)
    if not launch:
        raise ValueError(f'这台电脑上没找到 {sheet["program"]}。')
    if seen != print_:
        raise ValueError('启动命令刚刚变了，请重新看一眼再确认。')
    vault().save(ok_slot(sheet_id), print_)
    return row(sheet_id, *one(sheet_id))


def set_secret(sheet_id, name, value):
    owner_only()
    sheet, problem, _ = one(sheet_id)
    if problem or name not in sheet.get('secrets', {}):
        raise ValueError('这个接入单没有这一项。')
    vault().save(slot(sheet_id, name), value)
    return True


def clear_secret(sheet_id, name):
    owner_only()
    sheet, _, _ = one(sheet_id)
    if not isinstance(sheet.get('secrets'), dict) or name not in sheet['secrets']:
        raise ValueError('这个接入单没有这一项。')
    return vault().delete(slot(sheet_id, name))


def picker_agents():
    """One lookup per command. User sheets remain opt-in through settings only."""
    from core.bases import lowbox
    previous = tried()
    isolated = lowbox.on()
    for key, (sheet, problem, mine) in acp.sheets().items():
        # Cursor restricts automated access even though its CLI implements ACP.
        if problem or key == 'cursor' or (isolated and not mine):
            continue
        try:
            fingerprint, launch = acp.fingerprint(sheet)
            if not launch:
                continue
            base = keyed(f'acp-{key}', sheet, problem, mine)()
            if sheet.get('secrets', {}).keys() - base.secret_values().keys():
                continue
            confirmed = base.confirmed(fingerprint)
            if mine:
                if confirmed and previous.get(key) == fingerprint:
                    yield dict(id=key, title=base.title, confirmed=True, manual=True)
            else:
                yield dict(id=key, title=base.title, command=shown(launch), env=sheet.get('env', {}),
                           confirmed=confirmed, fingerprint=fingerprint)
        except (Stop, OSError, ValueError):
            continue


def try_it(sheet_id, wait=30, *, session=False, expected=None):
    """Settings checks initialize. The picker also requires a new empty session, never a prompt."""
    owner_only()
    from core.bases import lowbox
    if lowbox.on():   # members run at low integrity: a program they may have shaped is not started here at the user's level either
        raise ValueError('更严的隔离开着，软件不在这里直接起它试。')
    sheet, problem, mine = one(sheet_id)
    base = keyed(f'acp-{sheet_id}', sheet, problem, mine)()
    state, why = base.usable()
    if state is False:
        raise ValueError(why)
    fingerprint, launch = acp.fingerprint(sheet)
    if not launch or not base.confirmed(fingerprint) or (session and (mine or expected != fingerprint)):
        raise ValueError('启动命令刚刚变了，请重新看一眼再确认。')
    env = {k: v for k, v in dict(os.environ, **base.env(), **base.secret_values()).items() if v is not None}
    if session:
        with tempfile.TemporaryDirectory(ignore_cleanup_errors=True) as folder:
            handshake(launch, env, folder, wait, base.title, True)
        return dict(ready=base.confirmed(fingerprint) and fingerprint == acp.fingerprint(sheet)[0])
    got = handshake(launch, env, str(Path.home()), wait, base.title, False)
    caps = got.get('agentCapabilities') if isinstance(got.get('agentCapabilities'), dict) else {}
    info = got.get('agentInfo') if isinstance(got.get('agentInfo'), dict) else {}
    mark_tried(sheet_id, fingerprint)   # it answered: the guide may offer it now (tools/onboard.py acp_offers)
    return dict(protocol=got.get('protocolVersion'), name=info.get('name'), version=info.get('version'), load=bool(caps.get('loadSession')),
                resume=isinstance((caps.get('sessionCapabilities') or {}).get('resume'), dict), images=bool((caps.get('promptCapabilities') or {}).get('image')),
                login=[m.get('name') or m.get('id') for m in got.get('authMethods') or [] if isinstance(m, dict)])


def handshake(launch, env, folder, wait, title, session):
    deadline = time.monotonic() + wait
    proc = subprocess.Popen(launch, stdin=subprocess.PIPE, stdout=subprocess.PIPE, stderr=subprocess.DEVNULL,
                            creationflags=HIDE, env=env, cwd=folder)
    reader = None

    def call(number, method, params):
        nonlocal reader
        reply = []

        def read():
            try:
                while line := proc.stdout.readline(1_000_000):
                    if len(line) >= 1_000_000:
                        return
                    try:
                        msg = json.loads(line)
                    except (ValueError, RecursionError):
                        continue
                    if not isinstance(msg, dict) or msg.get('id') != number or 'method' in msg:
                        continue
                    if 'error' not in msg and isinstance(msg.get('result'), dict):
                        reply.append(msg['result'])
                    return
            except (ValueError, OSError):
                pass

        try:
            proc.stdin.write((json.dumps(dict(jsonrpc='2.0', id=number, method=method, params=params)) + '\n').encode())
            proc.stdin.flush()
        except OSError:
            raise ValueError(f'{title} 启动了，但没有按 ACP 回话。') from None
        reader = threading.Thread(target=read, daemon=True)
        reader.start()
        reader.join(max(0, deadline - time.monotonic()))
        if not reply:
            raise ValueError(f'{title} 启动了，但 {wait} 秒内没有按 ACP 回话。看看启动参数对不对（有的程序要加 acp 或 --acp）。')
        return reply[0]

    try:
        got = call(1, 'initialize', dict(protocolVersion=1, clientInfo=dict(name='viola', version='1'),
                   clientCapabilities=dict(fs=dict(readTextFile=True, writeTextFile=True), terminal=False)))
        if session:
            if got.get('protocolVersion') != 1:
                raise ValueError(title)
            caps = got.get('agentCapabilities')
            auth = caps.get('auth') if isinstance(caps, dict) else None
            if isinstance(auth, dict) and isinstance(auth.get('status'), dict):
                state = call(3, 'auth/status', {}).get('state')
                if state not in ('authenticated', 'not_required'):
                    raise ValueError(title)
            sid = call(2, 'session/new', dict(cwd=folder, mcpServers=[])).get('sessionId')
            if not isinstance(sid, str) or not sid.strip() or proc.poll() is not None:
                raise ValueError(title)
        return got
    finally:
        if proc.poll() is None:
            if os.name == 'nt' and os.environ.get('SystemRoot'):
                with suppress(OSError, subprocess.TimeoutExpired):
                    subprocess.run([str(Path(os.environ['SystemRoot']) / 'System32/taskkill.exe'), '/T', '/F', '/PID', str(proc.pid)],
                                   capture_output=True, creationflags=HIDE, timeout=10)
            with suppress(OSError, subprocess.TimeoutExpired):
                if proc.poll() is None:
                    proc.kill()
                proc.wait(timeout=3)
        with suppress(OSError):
            proc.stdin.close()
        # A descendant may still own the pipe after the launcher exits. Closing a
        # buffered stream while readline holds its lock would defeat the deadline.
        if reader is None or not reader.is_alive():
            with suppress(OSError):
                proc.stdout.close()


OPS = {'list': lambda p: listing(), 'save': lambda p: save(p.get('sheet')), 'remove': lambda p: remove(p.get('id')),
       'confirm': lambda p: confirm(p.get('id'), p.get('fingerprint')), 'revoke': lambda p: vault().delete(ok_slot(one(p.get('id'))[0]['id'])),
       'set-secret': lambda p: set_secret(p.get('id'), p.get('name'), p.get('value')), 'clear-secret': lambda p: clear_secret(p.get('id'), p.get('name')),
       'try': lambda p: try_it(p.get('id'), session=p.get('session') is True, expected=p.get('fingerprint'))}


MEMBER_KEYS = ('CREATOR_SEAT', 'CREATOR_KIT_TOKEN', 'CREATOR_KIT_PASS', 'CREATOR_JOB')   # headless/common.py: a member's process carries one
MEMBER_WHY = 'AI 成员不能自己接 AI 程序、确认启动命令或存 API Key，这些只有用户在设置里能做。'


def owner_only():
    """A member's process may not act as the user here: add, confirm, change or try a program, or keep a key."""
    if any(str(os.environ.get(k) or '').strip() for k in MEMBER_KEYS):
        raise PermissionError(MEMBER_WHY)


def main():
    try:
        owner_only()
        got = json.loads(sys.stdin.buffer.readline(64_000).decode('utf-8'))
        op, payload = got.get('op'), got.get('payload') if isinstance(got.get('payload'), dict) else {}
        if op not in OPS:
            raise ValueError('不认识这个操作。')
        out = dict(ok=True, value=OPS[op](payload))
    except (ValueError, OSError, Stop, RecursionError) as error:
        out = dict(ok=False, error=str(error) or '这一步没做成。')
    sys.stdout.buffer.write((json.dumps(out, ensure_ascii=False) + '\n').encode('utf-8'))


if __name__ == '__main__':
    main()
