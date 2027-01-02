"""外部工具（MCP）启动器：各底座的配置里只写「用 Python 运行它，参数是工具名」，真实的命令、网址和密钥都在这里接上。

    python mcp_launch.py --user-dir 用户目录 [--project 项目文件夹] 工具名      当中继：底座那一侧是标准输入输出的 MCP 服务
    python mcp_launch.py --user-dir 用户目录 --probe 工具名                     连通测试（20 秒；npx、uvx 这类第一次要下载的 5 分钟），回一行 JSON
    python mcp_launch.py --user-dir 用户目录 --probe -                          同上，测的是标准输入里给的一份还没保存的配置

它做的事：按名字查用户目录的 外部工具.json；从 Windows 凭据管理器取这个工具的密钥，只放进真实服务的环境变量或请求头
（不进命令行、不进底座的环境、不进项目）；转发 tools/list 时去掉会另开 AI、定时运行、给别处发消息的函数，调用它们直接回错误；
每次调用有超时（默认 100 秒）和输出上限（默认 2 万字）；转给底座的所有内容里，已知的密钥值一律换成 ***。
会写项目以外、会调别的 AI 的工具，只有用户在设置里给这个项目放行过才启动。
外壳导入和设置页也用这里的 write_secret / delete_secret 往凭据管理器里存、删软件自己的条目。
"""
import argparse
import ctypes
import json
import os
import sys
import threading
import time
from pathlib import Path

sys.path.insert(0, str(Path(__file__).resolve().parents[1]))
from plugins.mcp import config, rpc, spend  # noqa: E402

PROBE_S = 20
# npx、uvx 第一次起来要先下载工具包：量过，npx 默认源约 17 秒、uvx 默认源约 73 秒，国内直连更慢；下完它自己就起来回话
FETCH_S = 300
DROP = ('CREATOR_KIT_TOKEN', 'CREATOR_KIT_PASS', 'CREATOR_SEAT', 'CREATOR_JOB')   # 席位的钥匙不交给外部工具：它不能借席位的名义给软件递话
DENIED = '函数 {name} 会另开 AI、定时运行或给别处发消息，软件不给用。'
LATE = '外部工具 {server} 的 {name} 超过 {s} 秒没有回应，软件按超时停了这次调用。'


AWAY = '{name} 的 {function} 会扣用户账号里的积分，要软件核对过用户的答应才能调；这会儿问不到软件，这次没有调，也没有扣。过几秒再试一次，还不行就告诉用户。'


def allowed(name, function, project, arguments):
    """'' 是这一次可以调；不然是给成员的那句话。用户答应没有，由正开着这个项目的软件来核对：中继跑在成员的 AI 程序里，核对签名的钥匙不能交到这边。"""
    from core.desk import project as desk
    try:
        got = desk.hand(project, ['paid', 'mcp', name, function, json.dumps(arguments, ensure_ascii=False)])
        why, code = json.loads(got['text']) if got and got['code'] == 0 else ('', 1)
    except (OSError, ValueError, TypeError, desk.No):
        why, code = '', 1
    return why or (AWAY.format(name=name, function=function) if code else '')


# ---- Windows 凭据管理器（写入和删除，给外壳导入和设置页用）

def _advapi():
    api = config._advapi()
    api.CredWriteW.argtypes = (ctypes.POINTER(config._Credential), ctypes.c_uint32)
    api.CredWriteW.restype = ctypes.c_bool
    api.CredDeleteW.argtypes = (ctypes.c_wchar_p, ctypes.c_uint32, ctypes.c_uint32)
    api.CredDeleteW.restype = ctypes.c_bool
    return api


def _own(target):
    if not str(target).startswith(config.PREFIX) or len(target) > 256:
        raise config.Problem(f'密钥条目名要以 {config.PREFIX} 开头：{target}')


_MCP_FILE_LOCK = threading.Lock()


def _posix_mcp_mutate(mutator):
    import fcntl
    import secrets
    import stat
    path = config.secret_store_path()
    folder = path.parent
    if folder.is_symlink() or path.is_symlink():
        raise config.Problem('外部工具密钥目录包含符号链接，拒绝写入。')
    try:
        folder.mkdir(mode=0o700, parents=True, exist_ok=True)
        dir_fd = os.open(folder, os.O_RDONLY | getattr(os, 'O_DIRECTORY', 0) | getattr(os, 'O_NOFOLLOW', 0))
        try:
            dst = os.fstat(dir_fd)
            if not stat.S_ISDIR(dst.st_mode) or dst.st_uid != os.getuid():
                raise config.Problem('外部工具密钥目录类型或所有者不安全，拒绝写入。')
            os.fchmod(dir_fd, 0o700)
        finally:
            os.close(dir_fd)
        lock_path = folder / f'.{path.name}.lock'
        if lock_path.is_symlink():
            raise config.Problem('外部工具密钥锁文件是符号链接，拒绝写入。')
        with _MCP_FILE_LOCK:
            lfd = os.open(lock_path, os.O_CREAT | os.O_RDWR | getattr(os, 'O_NOFOLLOW', 0), 0o600)
            try:
                lst = os.fstat(lfd)
                if not stat.S_ISREG(lst.st_mode) or lst.st_uid != os.getuid():
                    raise config.Problem('外部工具密钥锁文件类型或所有者不安全，拒绝写入。')
                os.fchmod(lfd, 0o600)
                fcntl.flock(lfd, fcntl.LOCK_EX)
                try:
                    data = config._read_posix_secrets()
                    changed = mutator(data)
                    if not changed:
                        return
                    tmp = folder / f'.{path.name}.{os.getpid()}.{secrets.token_hex(6)}.tmp'
                    fd = os.open(tmp, os.O_CREAT | os.O_EXCL | os.O_WRONLY | getattr(os, 'O_NOFOLLOW', 0), 0o600)
                    try:
                        os.fchmod(fd, 0o600)
                        with os.fdopen(fd, 'w', encoding='utf-8') as f:
                            fd = -1
                            json.dump(data, f, ensure_ascii=False, indent=1)
                            f.flush()
                            os.fsync(f.fileno())
                        os.replace(tmp, path)
                    except BaseException:
                        if fd >= 0:
                            os.close(fd)
                        tmp.unlink(missing_ok=True)
                        raise
                finally:
                    fcntl.flock(lfd, fcntl.LOCK_UN)
            finally:
                os.close(lfd)
    except config.Problem:
        raise
    except OSError as error:
        raise config.Problem(f'外部工具密钥写入失败（{type(error).__name__}）。') from error


def write_secret(target, value):
    """存一条（Windows 凭据管理器 GENERIC，非 Windows 存进 0600 私有文件）。"""
    _own(target)
    text = str(value)
    blob = text.encode('utf-16-le')
    if len(blob) > 2560:
        raise config.Problem('这个密钥太长了（Windows 凭据管理器一条最多 1280 个字）。')
    if os.name != 'nt':
        def _put(data):
            data[target] = text
            return True
        _posix_mcp_mutate(_put)
        return
    buffer = (ctypes.c_ubyte * max(1, len(blob))).from_buffer_copy(blob or b'\0')
    cred = config._Credential(Type=1, TargetName=target, CredentialBlobSize=len(blob), CredentialBlob=ctypes.cast(buffer, ctypes.POINTER(ctypes.c_ubyte)),
                              Persist=2, UserName='viola')
    if not _advapi().CredWriteW(ctypes.byref(cred), 0):
        raise config.Problem(f'存进凭据管理器失败（错误 {ctypes.get_last_error()}）。')


def delete_secret(target):
    """删一条；本来就没有也算删好了。"""
    _own(target)
    if os.name != 'nt':
        def _pop(data):
            return data.pop(target, None) is not None
        _posix_mcp_mutate(_pop)
        return
    if not _advapi().CredDeleteW(target, 1, 0) and ctypes.get_last_error() != 1168:   # ERROR_NOT_FOUND
        raise config.Problem(f'从凭据管理器删除失败（错误 {ctypes.get_last_error()}）。')


def _read_optional(target):
    try:
        return config.read_secret(target)
    except (config.Problem, KeyError):
        return None


def write_chunked_secret(target, value):
    _own(target)
    previous = _read_optional(target)
    old_count = config.chunk_count(previous)
    chunks, start = [], 0
    while start < len(value):
        chunk = value[start:start + 900]
        while len(chunk.encode('utf-16-le')) > 2560:
            chunk = chunk[:-1]
        chunks.append(chunk)
        start += len(chunk)
    if len(chunks) > 999:
        raise config.Problem('密钥超出凭据管理器的分片容量。')
    split = len(chunks) > 1 or value.startswith(config.CHUNKED)
    count = max(1, len(chunks)) if split else 0
    prior_chunks = [_read_optional(f'{target}#{i}') for i in range(min(old_count, count))]
    written = 0
    try:
        if split:
            for i, chunk in enumerate(chunks):
                write_secret(f'{target}#{i}', chunk)
                written += 1
        write_secret(target, f'{config.CHUNKED}{count}' if split else value)
    except config.Problem:
        for i in range(written):
            part = f'{target}#{i}'
            if i < len(prior_chunks) and prior_chunks[i] is not None:
                write_secret(part, prior_chunks[i])
            else:
                delete_secret(part)
        raise
    for i in range(count, old_count):
        delete_secret(f'{target}#{i}')


def delete_chunked_secret(target):
    _own(target)
    for i in range(config.chunk_count(_read_optional(target))):
        delete_secret(f'{target}#{i}')
    delete_secret(target)


def resolve(name, spec, reader=None):
    """Resolve the current token and provide a relay-only refresh hook."""
    oauth = config.oauth_enabled(spec) and not config.has_authorization(spec.get('headers'))
    token = None
    if oauth and name and reader is None:
        from tools import mcp_oauth
        spec, token = mcp_oauth.ensure_valid_token(name, spec['url'])
        ref = spec['oauth']['token_ref']
        reader = lambda key: token if key == ref else config.read_secret(key)
    env, headers, secrets = config.resolve(spec, reader)

    def refresh(current):
        rejected = current['Authorization'].removeprefix('Bearer ')
        try:
            fresh = mcp_oauth.force_refresh(name, spec['url'], rejected)
        except (config.Problem, OSError) as error:
            raise rpc.Unauthorized(str(error) if isinstance(error, config.Problem) else config.LOGIN_REQUIRED) from None
        secrets.append(fresh)
        return dict(current, Authorization=f'Bearer {fresh}')

    return spec, env, headers, secrets, refresh if token else None


# ---- 中继

class Relay:
    def __init__(self, name, spec, given, project, reader=None):
        spec, env, headers, self.secrets, refresh = resolve(name, spec, reader)
        child = {k: v for k, v in os.environ.items() if k not in DROP}
        self.name, self.words = name, config.deny_words(given)
        self.project, self.paid = project or os.getcwd(), spend.paid(spec)   # 会扣钱的：每次调用前看用户答应没有
        self.timeout, self.limit = float(spec.get('timeout_s') or config.TIMEOUT_S), int(spec.get('max_chars') or config.MAX_CHARS)
        self.lists, self.calls, self.late, self.lock, self.out, self.closing = set(), {}, set(), threading.Lock(), sys.stdout.buffer, False
        child = dict(child, **env)
        needed(spec, child, verify=False)   # npx、uvx 起的：直接用统一找法找到的那个文件起，只看文件、不查版本
        self.link = rpc.connect(spec, child, headers, project or os.getcwd(), self.upstream, refresh)
        threading.Thread(target=self.clock, daemon=True).start()

    def write(self, msg):
        text = config.redact(json.dumps(msg, ensure_ascii=False), self.secrets)
        with self.lock:
            self.out.write((text + '\n').encode('utf-8'))
            self.out.flush()

    def error(self, ident, why, code=-32000):
        self.write(dict(jsonrpc='2.0', id=ident, error=dict(code=code, message=config.redact(why, self.secrets))))

    def downstream(self, msg):
        """底座发来的一条。"""
        method, ident = msg.get('method'), msg.get('id')
        if method == 'tools/call' and ident is not None:
            called = str((msg.get('params') or {}).get('name') or '')
            if config.denied(called, self.words):
                return self.error(ident, DENIED.format(name=called), -32601)
            given = (msg.get('params') or {}).get('arguments')
            if self.paid is not None and spend.charges(self.paid, called, given if isinstance(given, dict) else {}) and (why := allowed(self.name, called, self.project, given)):
                return self.error(ident, why)
            with self.lock:
                self.calls[ident] = (called, time.monotonic() + self.timeout, (msg.get('params') or {}).get('arguments'))
        elif method == 'tools/list' and ident is not None:
            with self.lock:
                self.lists.add(ident)
        try:
            self.link.send(msg)
        except rpc.Gone as gone:
            if ident is not None and method:
                self.error(ident, str(gone))

    def upstream(self, msg):
        """真实服务发来的一条；None 是它结束了。"""
        if msg is None:
            if self.closing:   # the harness let go first: a plain end
                os._exit(0)
            said = config.redact(self.link.said(), self.secrets)
            sys.stderr.write(f'外部工具 {self.name} 结束了。{said[-800:]}\n')
            sys.stderr.flush()
            os._exit(1)
        ident = msg.get('id')
        with self.lock:
            listing, call, late = ident in self.lists, self.calls.pop(ident, None), ident in self.late
            self.lists.discard(ident)
            self.late.discard(ident)
        if late:   # 已经按超时回过错误了
            return
        result = msg.get('result') if isinstance(msg.get('result'), dict) else None
        if listing and result is not None:
            result['tools'] = [t for t in result.get('tools') or [] if isinstance(t, dict) and not config.denied(t.get('name', ''), self.words)]
        if call and result is not None and self.paid is not None:
            spend.heard(self.name, call[0], self.project, call[2])
        if call and result is not None:
            result['content'] = self.clipped(result.get('content'))
        self.write(msg)

    def clipped(self, content):
        out, left = [], self.limit
        for part in content if isinstance(content, list) else []:
            if isinstance(part, dict) and part.get('type') == 'text':
                text = str(part.get('text') or '')
                part = dict(part, text=config.clip(text, max(left, 0)) if len(text) > left else text)
                left -= len(text)
            out.append(part)
        return out

    def clock(self):
        while True:
            time.sleep(0.2)
            now = time.monotonic()
            with self.lock:
                due = [(i, c) for i, c in self.calls.items() if c[1] <= now]
                for ident, _ in due:
                    self.calls.pop(ident)
                    self.late.add(ident)
            for ident, (called, *_) in due:
                self.error(ident, LATE.format(server=self.name, name=called, s=round(self.timeout)))
                try:
                    self.link.send(dict(jsonrpc='2.0', method='notifications/cancelled', params=dict(requestId=ident, reason='timeout')))
                except rpc.Gone:
                    pass

    def run(self):
        for raw in sys.stdin.buffer:
            try:
                msg = json.loads(raw.decode('utf-8', 'replace'))
            except ValueError:
                continue
            for one in msg if isinstance(msg, list) else [msg]:
                if isinstance(one, dict):
                    self.downstream(one)
        self.closing = True
        self.link.close()


def server(given, name, project):
    """(配置, 为什么不能用)。"""
    spec = given['servers'].get(name)
    if spec is None:
        return None, f'软件的外部工具里没有 {name}（或者它的写法不完整），去「设置 → 外部工具（MCP）」里看看。'
    if not config.ready(spec):   # 第一次要下载的还没在设置里试通
        return None, config.NOT_READY.format(name=name)
    if config.risky(spec) and not (project and config.approved(name, project)):
        return None, f'{name} 会写项目文件夹以外的位置或调用别的 AI，这个项目还没有放行它，软件不启动它。去项目的外部工具开关里允许它。'
    return spec, ''


def needed(spec, child, verify=True):
    """本机程序要先装好的（npx 要 Node.js、uvx 要 uv）：查一次。找到了就让这次用找到的 npx、uvx 文件起（spec['_exe']，只在这次的内存里），
    Node.js、uv 的文件夹加到 child（外部工具子进程的环境）PATH 最后。回 mcp_needs.check 的结果或 None。"""
    if spec.get('type', 'stdio') != 'stdio':
        return None
    from shell import mcp_needs
    try:
        need = mcp_needs.check(spec.get('command'), spec.get('preset'), verify)
    except Exception:   # noqa: BLE001 - 查不成就照原来的路起，起不来有起不来的那句话
        return None
    if need and need['ok']:
        if need.get('exe'):
            spec['_exe'] = need['exe']
        mcp_needs.put_on_path(need, child)
    return need


def probe(spec, given, reader=None, name=None):
    """{ok, tools, hidden} 或 {ok: false, why}：先查要的程序在不在（needs），再启动、初始化、列函数。
    初始化 20 秒为限；npx、uvx 这类第一次要先下载的，等到 FETCH_S。"""
    secrets, session, shown = [], None, {}
    try:
        spec, env, headers, secrets, refresh = resolve(name, spec, reader)
        child = dict({k: v for k, v in os.environ.items() if k not in DROP}, **env)
        need = needed(spec, child)
        if need:
            from shell import mcp_needs
            shown = dict(needs=mcp_needs.shown(need))
            if not need['ok']:   # 不起一个注定起不来的程序
                return dict(ok=False, why=need['why'], **shown)
        wait = FETCH_S if spec.get('type', 'stdio') == 'stdio' and rpc.fetches(spec.get('command')) else PROBE_S
        session = rpc.Session(spec, child, headers, os.getcwd(), refresh)
        session.open(wait)
        tools = session.tools(PROBE_S)
        words = config.deny_words(given)
        hidden = [t['name'] for t in tools if config.denied(t['name'], words)]
        return dict(ok=True, tools=len(tools) - len(hidden), hidden=len(hidden), **shown)
    except (config.Problem, rpc.Gone) as why:
        if (not config.has_authorization(spec.get('headers'))
                and (isinstance(why, rpc.Unauthorized) or config.LOGIN_REQUIRED in str(why))):
            return dict(ok=False, oauth_required=True, why=config.LOGIN_REQUIRED)
        said = session.link.said() if session else ''
        return dict(ok=False, why=config.redact(str(why), secrets), **({'detail': config.redact(said, secrets)[-1500:]} if said else {}), **shown)
    finally:
        if session:
            session.close()


def main(argv=None):
    p = argparse.ArgumentParser(prog='mcp_launch.py')
    p.add_argument('--user-dir', required=True)
    p.add_argument('--project', default='')
    p.add_argument('--probe', action='store_true')
    p.add_argument('--mounted', action='store_true')   # the line the core writes for a harness (core/bases/base.py mounts)
    p.add_argument('name')
    args = p.parse_args(argv)
    if any(os.environ.get(k) for k in DROP) and (args.probe or not args.mounted):   # a member's own command, not its harness mounting the tools
        from tools.prefs_folder import noted
        noted(f'mcp_launch {args.name}')
        sys.stderr.write('外部工具只由 AI 程序照软件里的设置启动，成员自己的命令调不了它。要用就直接调已经接好的外部工具函数。\n')
        return 2
    os.environ['CREATOR_USER_DIR'] = args.user_dir
    sys.stdout.reconfigure(encoding='utf-8')
    sys.stderr.reconfigure(encoding='utf-8', errors='backslashreplace')
    try:
        given = config.load()
        if args.probe:
            if args.name == '-':
                spec = json.loads(sys.stdin.buffer.read().decode('utf-8-sig'))
                spec = spec if config.well_formed(spec) else None
                found = probe(spec, given) if spec else dict(ok=False, why='配置写得不完整：本机程序要有命令，网址要以 http:// 或 https:// 开头。')
            else:
                spec, why = (given['servers'].get(args.name), '') if args.name in given['servers'] else (None, f'没有叫 {args.name} 的外部工具。')
                found = probe(spec, given, name=args.name) if spec else dict(ok=False, why=why)
            print(json.dumps(found, ensure_ascii=False))
            return 0 if found['ok'] else 1
        spec, why = server(given, args.name, args.project)
        if not spec:
            sys.stderr.write(why + '\n')
            return 2
        Relay(args.name, spec, given, args.project).run()
        return 0
    except (config.Problem, rpc.Gone, ValueError) as why:
        sys.stderr.write(f'{why}\n')
        return 2


if __name__ == '__main__':
    sys.exit(main())
