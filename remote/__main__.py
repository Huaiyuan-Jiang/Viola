"""Command line of the remote daemon: python -B -m remote <command>. Every command prints one JSON object (add --json for one line).

  serve [--port 18443] [--real|--fake] [--node-id ID] [--node-name NAME]     run the daemon (127.0.0.1 only)
  status [--full]                                                            is it running, on which port, which node
  stop                                                                       ask the running daemon to shut down
  pair-token [--base-url URL]                                                a 5 minute one-time code for a phone (daemon must run); the link is URL/#pair=CODE
  passcode --show | --rotate                                                 the passcode / a new one
  peer add --name N --url U (--token-stdin | --token T) [--id ID] [--no-probe] | peer list | peer remove ID | peer test ID
  tunnel tailscale start|stop|status [--port P]                              Tailscale Serve on :8443 (never 443)
  tunnel cloudflare start|stop|status [--mode quick|named] [--token-stdin] [--hostname H]    (needs the running daemon and a passcode)
  qr (--text TEXT | --text-stdin)                                            the SVG of a QR code (stdin keeps the text off the command line)"""
import argparse
import http.client
import json
import os
import secrets
import sys
from urllib.parse import urlsplit
from pathlib import Path

from headless.link import refuse_member

from . import auth as authmod
from . import peers as peermod
from . import qr as qrmod
from .tunnels import TAILSCALE_PORT, Cloudflare, Tailscale, TunnelError, find_cloudflared


def emit(value, one_line=False):
    text = json.dumps(value, ensure_ascii=False, indent=None if one_line else 2)
    sys.stdout.write(text + '\n')
    sys.stdout.flush()


MOVED = '手机入口已变动，请重新打开手机连接。'
UNREACHED = '这个域名还连不上，没有生成配对码。域名刚设好的话，等几分钟再试。还不行就看看电脑能不能上网，域名有没有填错。'
OTHER_PAGE = '这个域名打开的不是这台电脑的手机页面，没有生成配对码。请在 Cloudflare 里把它指向这台电脑的隧道；域名前面加了登录页的话，先关掉再试。'


def entry_problem(directory, store, base):
    """Why the address does not open this computer's phone page, '' when it does. Asked for without cookies, credentials, redirects or a pairing code."""
    challenge = secrets.token_hex(32)
    status, out = call_daemon(directory, store, 'GET', '/api/health?probe=' + challenge)
    expected = out.get('proof')
    if status != 200 or not isinstance(expected, str) or len(expected) != 64:
        return MOVED
    try:
        target = urlsplit(base)
        if target.scheme != 'https' or not target.hostname or target.username is not None or target.path or target.query or target.fragment:
            return MOVED
        conn = http.client.HTTPSConnection(target.hostname, target.port or 443, timeout=5)
        try:
            conn.request('GET', '/', headers={'X-Creator-Probe': challenge, 'Cache-Control': 'no-cache'})
            resp = conn.getresponse()
            if resp.status >= 500:   # the domain answers, the way from it to this computer does not (yet)
                return UNREACHED
            return '' if resp.status == 200 and resp.getheader('X-Creator-Proof') == expected else OTHER_PAGE
        finally:
            conn.close()
    except (OSError, ValueError, http.client.HTTPException):
        return UNREACHED


def state_path(directory):
    return Path(directory) / 'remote_state.json'


def read_state(directory):
    """(state dict or None, alive). Alive only when that process still runs and is the one that wrote the file."""
    from headless.server import state_file_owner
    path = state_path(directory)
    pid, alive = state_file_owner(path)
    if pid is None:
        return None, False
    try:
        return json.loads(path.read_text(encoding='utf-8')), alive
    except (OSError, ValueError):
        return None, False


def call_daemon(directory, store, method, path, body=None, timeout=60):
    """One authenticated request to the running daemon on this machine: (status, json). Raises RuntimeError when it is not running."""
    state, alive = read_state(directory)
    if not state or not alive:
        raise RuntimeError('远控服务没有在运行。先运行 python -B -m remote serve。')
    passcode = store.get(authmod.PASSCODE_SLOT) or ''
    conn = http.client.HTTPConnection('127.0.0.1', int(state['port']), timeout=timeout)
    try:
        headers = {'Authorization': 'Bearer ' + passcode, 'Accept': 'application/json'}
        data = None
        if body is not None:
            data = json.dumps(body).encode('utf-8')
            headers['Content-Type'] = 'application/json'
        conn.request(method, path, body=data, headers=headers)
        resp = conn.getresponse()
        raw = resp.read()
        try:
            return resp.status, json.loads(raw.decode('utf-8'))
        except ValueError:
            return resp.status, {}
    except OSError as error:
        raise RuntimeError('连不上本机的远控服务：' + str(error)) from None
    finally:
        conn.close()


def build_parser():
    p = argparse.ArgumentParser(prog='python -m remote', description=__doc__, formatter_class=argparse.RawDescriptionHelpFormatter)
    p.add_argument('--state-dir', help='where remote_state.json, remote_peers.json and the secret file live (default %%APPDATA%%/creator-shell)')
    p.add_argument('--json', action='store_true', help='one line of JSON')
    sub = p.add_subparsers(dest='cmd', required=True)
    s = sub.add_parser('serve')
    s.add_argument('--port', type=int, default=int(os.environ.get('CREATOR_REMOTE_PORT') or 18443))
    s.add_argument('--host', default='127.0.0.1')
    mode = s.add_mutually_exclusive_group()
    mode.add_argument('--real', action='store_true')
    mode.add_argument('--fake', action='store_true')
    s.add_argument('--node-id')
    s.add_argument('--node-name')
    s.add_argument('--user-dir')
    st = sub.add_parser('status')
    st.add_argument('--full', action='store_true')
    sub.add_parser('stop')
    sub.add_parser('name').add_argument('--stdin', action='store_true', help='the new name on the first line of stdin')
    pt = sub.add_parser('pair-token')
    pt.add_argument('--base-url', default='')
    pc = sub.add_parser('passcode')
    g = pc.add_mutually_exclusive_group(required=True)
    g.add_argument('--show', action='store_true')
    g.add_argument('--rotate', action='store_true')
    peer = sub.add_parser('peer').add_subparsers(dest='peer_cmd', required=True)
    add = peer.add_parser('add')
    add.add_argument('--name', default='')
    add.add_argument('--url', required=True)
    add.add_argument('--id')
    add.add_argument('--token', help='visible in the process list; prefer --token-stdin')
    add.add_argument('--token-stdin', action='store_true', help='read the token from the first line of stdin (preferred)')
    add.add_argument('--no-probe', action='store_true')
    peer.add_parser('list')
    rm = peer.add_parser('remove')
    rm.add_argument('id')
    peer.add_parser('test').add_argument('id')
    tun = sub.add_parser('tunnel').add_subparsers(dest='tunnel_which', required=True)
    for which in ('tailscale', 'cloudflare'):
        t = tun.add_parser(which)
        t.add_argument('action', choices=('start', 'stop', 'status'))
        t.add_argument('--port', type=int)
        if which == 'cloudflare':
            t.add_argument('--mode', choices=('quick', 'named'), default='quick')
            t.add_argument('--token-stdin', action='store_true')
            t.add_argument('--hostname', default='')
    q = sub.add_parser('qr')
    qt = q.add_mutually_exclusive_group(required=True)
    qt.add_argument('--text')
    qt.add_argument('--text-stdin', action='store_true')
    return p


def main(argv=None):
    try:
        sys.stdout.reconfigure(encoding='utf-8')
        sys.stderr.reconfigure(encoding='utf-8')
    except (AttributeError, OSError):
        pass
    args = build_parser().parse_args(argv)
    directory = Path(args.state_dir) if args.state_dir else authmod.state_dir()
    one = args.json
    try:
        refuse_member()   # the passcode, a pairing code and the tunnels are the user's: whoever holds one of them answers as the user
        return run(args, directory, authmod.SecretStore(directory), one)
    except (peermod.PeerError, TunnelError, RuntimeError, ValueError, PermissionError) as error:
        emit(dict(ok=False, error=str(error), **({'link': error.link} if getattr(error, 'link', '') else {})), one)
        return 1


def run(args, directory, store, one):
    cmd = args.cmd
    if cmd == 'serve':
        from .server import RemoteDaemon
        daemon = RemoteDaemon(host=args.host, port=args.port, real=True if args.real else (False if args.fake else None), directory=directory,
                              secrets_store=store, node_id=args.node_id, node_name=args.node_name, user_dir=args.user_dir)
        sys.stderr.write(f'远控服务在 http://127.0.0.1:{daemon.port} 运行（节点 {daemon.node_id}）。\n')
        daemon.serve_forever()
        return 0
    if cmd == 'status':
        state, alive = read_state(directory)
        manager = authmod.AuthManager(store, enabled=False)
        from .server import node_identity
        nid, name = node_identity(directory)
        out = dict(ok=True, running=bool(alive), authEnabled=manager.enabled, stateDir=str(directory), nodeId=nid, nodeName=name)   # renamed while off too
        if alive and state:
            out.update(pid=state.get('pid'), port=state.get('port'), nodeId=state.get('nodeId'), mode=state.get('mode'))
            if args.full:
                _, got = call_daemon(directory, store, 'GET', '/api/nodes/self/api/tunnels/status')
                out.update(tailscale=got.get('tailscale'), cloudflare=got.get('cloudflare'))
        elif args.full:
            out.update(tailscale=Tailscale().status(), cloudflare=Cloudflare(lambda: False).status())
        emit(out, one)
        return 0
    if cmd == 'name':
        from .server import renamed
        nid, name = renamed(directory, sys.stdin.readline() if args.stdin else '')
        emit(dict(ok=True, nodeId=nid, nodeName=name), one)
        return 0
    if cmd == 'stop':
        status, got = call_daemon(directory, store, 'POST', '/api/admin/shutdown', {})
        emit(dict(ok=status == 200), one)
        return 0 if status == 200 else 1
    if cmd == 'pair-token':
        if args.base_url:
            status, channels = call_daemon(directory, store, 'GET', '/api/nodes/self/api/tunnels/status')
            if status != 200 or not any(ch.get('running') and ch.get('url') == args.base_url.rstrip('/')
                                        for ch in (channels.get('tailscale') or {}, channels.get('cloudflare') or {})):
                raise RuntimeError(MOVED)
            cf = channels.get('cloudflare') or {}
            base = args.base_url.rstrip('/')
            if cf.get('running') and cf.get('url') == base and cf.get('mode') != 'quick' and (problem := entry_problem(directory, store, base)):
                raise RuntimeError(problem)
        status, got = call_daemon(directory, store, 'POST', '/api/auth/pair-token', {})
        if status != 200:
            raise RuntimeError(got.get('error') or '配对码没有生成。')
        out = dict(ok=True, pairToken=got['pairToken'], expiresAt=got['expiresAt'])
        if args.base_url:
            out['url'] = args.base_url.rstrip('/') + '/#pair=' + got['pairToken']   # a fragment never goes to the server or a proxy log
        emit(out, one)
        return 0
    if cmd == 'passcode':
        manager = authmod.AuthManager(store, enabled=False)
        value = manager.rotate() if args.rotate else manager.ensure_passcode()
        if not value:
            raise RuntimeError('读不到已保存的口令，请稍后再试。')
        emit(dict(ok=True, passcode=value), one)
        return 0
    if cmd == 'peer':
        node = peermod.PeerStore(directory, store, _self_id(directory))
        if args.peer_cmd == 'list':
            emit(dict(ok=True, peers=node.list()), one)
        elif args.peer_cmd == 'remove':
            emit(dict(ok=node.remove(args.id)), one)
        elif args.peer_cmd == 'test':
            emit(peer_test(node, args.id), one)
        else:
            token = sys.stdin.readline().strip() if args.token_stdin else (args.token or '')
            saved = peermod.add_peer(node, args.name, args.url, token, args.id, probe=not args.no_probe)
            emit(dict(ok=True, node=saved), one)
        return 0
    if cmd == 'tunnel':
        return tunnel(args, directory, store, one)
    if cmd == 'qr':
        text = sys.stdin.readline().rstrip('\r\n') if args.text_stdin else args.text
        emit(dict(ok=True, svg=qrmod.to_svg(text)), one)
        return 0
    return 2


def peer_test(node, peer_id):
    peer = node.get(peer_id)
    if peer is None:
        raise ValueError('没有这台电脑。')
    out = dict(ok=True, id=peer_id, online=False, status=0, error='')
    try:
        status, _ = peermod.peer_json(peer['url'], node.token(peer_id), 'GET', '/api/nodes/self/v1/health')
        out.update(status=status, online=status == 200, error='那台电脑不认这个口令。' if status == 401 else ('' if status == 200 else f'那台电脑回了 {status}。'))
    except (OSError, peermod.PeerError, http.client.HTTPException) as error:
        out['error'] = str(error) if isinstance(error, peermod.PeerError) else '连不上那台电脑。'
    return out


def _self_id(directory):
    from .server import node_identity
    return node_identity(directory)[0]


def _daemon_port(args, directory, off=False):
    if getattr(args, 'port', None):
        return args.port
    state, alive = read_state(directory)
    if alive and state:
        return int(state['port'])
    if not off:
        raise TunnelError('先打开远控服务。')
    # Turning off what stayed on after the service closed: by the port it last had, else the one it always starts on, so another program's entry is never closed
    return int((state or {}).get('port') or os.environ.get('CREATOR_REMOTE_PORT') or 18443)


def tunnel(args, directory, store, one):
    which, action = args.tunnel_which, args.action
    if which == 'tailscale':
        ts = Tailscale()
        if action == 'status':
            out = ts.status(_daemon_port(args, directory))
        elif action == 'start':
            out = ts.start(_daemon_port(args, directory))
        else:
            out = ts.stop(_daemon_port(args, directory, off=True))
        emit(dict(ok=True, port=TAILSCALE_PORT, tailscale=out), one)
        return 0
    if action == 'status':
        try:
            _, got = call_daemon(directory, store, 'GET', '/api/nodes/self/api/tunnels/status')
            emit(dict(ok=True, cloudflare=got.get('cloudflare')), one)
        except RuntimeError:
            emit(dict(ok=True, cloudflare=Cloudflare(lambda: False).status()), one)
        return 0
    body = dict(action=action)
    if action == 'start':
        body.update(mode=args.mode, hostname=args.hostname)
        if args.token_stdin:
            body['tunnelToken'] = sys.stdin.readline().strip()
    status, got = call_daemon(directory, store, 'POST', '/api/nodes/self/api/tunnels/cloudflare', body, timeout=90)
    if status != 200:
        raise RuntimeError(got.get('error') or 'Cloudflare 通道没有成功。')
    emit(dict(ok=True, cloudflare=got.get('cloudflare')), one)
    return 0


if __name__ == '__main__':
    sys.exit(main())
