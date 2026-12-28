"""An independently started service keeps this book until its key goes away. A phone uses the window's book (shell/spend.cjs)."""
import hmac
import secrets
import socketserver
import threading


class Take(socketserver.BaseRequestHandler):
    def handle(self):
        self.request.settimeout(3)
        try:
            with self.request.makefile('rb') as reader:
                packet = reader.read(96)
            body = packet[:64]
            sign = lambda kind: hmac.digest(self.server.secret, kind + body, 'sha256')
            if len(packet) != 96 or not hmac.compare_digest(packet[64:], sign(b'take')):
                return
            token, was, now = body[16:48], int.from_bytes(body[48:56], 'big'), int.from_bytes(body[56:], 'big')
            with self.server.lock:
                ok = self.server.used.get(token, 0) == was and now >= was
                if ok and now > was:
                    self.server.used[token] = now
            self.request.sendall(sign(b'ok' if ok else b'used'))
        except OSError:
            pass   # committed even if the caller has gone


_lock = threading.Lock()
_key = None


def own_key():
    global _key
    with _lock:
        if _key is None:
            secret = secrets.token_hex(32)
            try:
                server = socketserver.ThreadingTCPServer(('127.0.0.1', 0), Take)
                server.daemon_threads = True
                server.secret, server.used, server.lock = secret.encode(), {}, threading.Lock()
                threading.Thread(target=server.serve_forever, daemon=True).start()
                port = server.server_address[1]
            except (OSError, RuntimeError):
                port = 0   # the service can still start, but paying will explain and stop
            _key = f'{port}:{secret}'
        return _key
