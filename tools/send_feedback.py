"""软件端默认反馈上传脚本（只用标准库，与 shell/feedback.cjs 完全兼容）。

用法：
    python -B send_feedback.py <反馈文件夹路径> [--endpoint URL] [--timeout 60]

设计约定：
- 仅打包白名单文件，绝不打包 本机记录.json、符号链接或额外文件。
- zip 硬限 5 MB：超过时自动去掉 截图.png 重打一次；仍超过则返回退出码 4。
- 接收地址优先读 --endpoint，其次环境变量 CREATOR_FEEDBACK_ENDPOINT，再次同目录 feedback.json。
- 自查/测试环境变量（CREATOR_SMOKE / CREATOR_HIDDEN / CREATOR_CHECK_DIR / CREATOR_FAKE_ONLY）生效时，
  除非地址是本机 127.0.0.1 / localhost，否则绝不往线上发（退出码 2）。
- stdout 最后一行输出一行 JSON：{"message": "...", "reason": "...", "id": ..., "shot_dropped": ...}；绝不打印密钥或本机路径。
  message 是给修软件的人看的一句话，软件只把它记进 本机记录.json，界面上不显示；软件按退出码和 reason 判断结果。
  id：服务端收下时回的编号（没有就是 null）。shot_dropped：超 5 MB 自动去掉了截图为 true。
  reason：ok、no_endpoint、not_https、checking（测试模式拦下）、too_big、bad_folder、offline（连不上）、cert（证书不对）、
  cut（上传途中被断开，试了几次还是断）、timeout（超时）、noreply（整包发完了但没等到完整回应，服务器可能已经收下）、
  rate_limited、conversation_too_large（对话单独超限）、rejected（其他 400/413）、server。

退出码：
  0  收到并入队
  2  连不上网、超时、未配线上地址、地址不是 https，或测试模式拦下
  3  当天发送次数达上限（HTTP 429）
  4  附件超 5 MB 或格式不对（HTTP 400 / 413），或反馈文件夹读不了
  5  服务端出错（HTTP 5xx 或返回认不出）
"""
import argparse
import http.client
import io
import json
import os
import re
import socket
import ssl
import time
import sys
import urllib.error
import urllib.request
import zipfile
from pathlib import Path

WHITELIST = (
    '说明.txt',
    '版本.json',
    '项目.json',
    '成员当时的状态.json',
    '最近发生的事.json',
    '项目完整对话.txt',
    '没带上的.json',
    '最近的报错.json',
    '截图.png',
    '找程序记录.json',   # 认程序时找到什么、在哪找过（shell/feedback.cjs 的 FINDER，主进程写时已脱敏、不记 Key），用户说「我明明装了」时看得出为什么没认到
    '本地转写试转记录.txt',   # 勾了「最近的报错」时带上（shell/feedback.cjs 的 ASR_PROBE），漏了这一行默认发送时会被悄悄丢掉
)
MAX_ZIP_BYTES = 5 * 1024 * 1024
SIZE_CAPS = {'找程序记录.json': 64 * 1024}   # 超过就不放进包（shell/feedback.cjs 的 finderLog 同一个上限，那边超了根本不写）
HERE = Path(__file__).resolve().parent


def is_local(url: str) -> bool:
    return re.match(r'^https?://(127\.0\.0\.1|localhost)(:\d+)?/', str(url or '')) is not None


def load_config(env=None):
    env = os.environ if env is None else env
    cfg = dict(endpoint='', timeout=60)
    cfg_file = HERE / 'feedback.json'
    if cfg_file.is_file():
        try:
            cfg.update(json.loads(cfg_file.read_text(encoding='utf-8-sig')))
        except (OSError, ValueError):
            pass
    if not cfg.get('endpoint') and cfg.get('path'):   # 线上域名只写在同目录 service.json 的 base 里，换域名只改那一个地方
        try:
            base = json.loads((HERE / 'service.json').read_text(encoding='utf-8-sig')).get('base')
            if isinstance(base, str) and base.strip():
                cfg['endpoint'] = base.strip().rstrip('/') + str(cfg['path'])
        except (OSError, ValueError, AttributeError):
            pass
    if env.get('CREATOR_FEEDBACK_ENDPOINT'):
        cfg['endpoint'] = env['CREATOR_FEEDBACK_ENDPOINT'].strip()
    return cfg


ID_RE = re.compile(r'[0-9A-Za-z_-]{1,64}')


def emit(message: str, code: int, reason: str, fb_id=None, shot_dropped: bool = False) -> int:
    try:
        sys.stdout.reconfigure(encoding='utf-8', errors='replace')
    except (AttributeError, ValueError):
        pass
    print(json.dumps({'message': message, 'reason': reason, 'id': fb_id, 'shot_dropped': bool(shot_dropped)}, ensure_ascii=False))
    return code


def linked(path) -> bool:
    """符号链接或 Windows 目录联接（「挂载点」重解析标记，Python 3.11 没有 isjunction 也认得）。只看 is_symlink 时
    反馈文件夹是指到别处的目录联接也会照样打包发走。不看 0x400 那一位：OneDrive 按需下载的占位文件也有它。"""
    try:
        st = os.lstat(path)
    except OSError:
        return False
    return Path(path).is_symlink() or getattr(st, 'st_reparse_tag', 0) == 0xA0000003


def pack_folder(folder: Path, include_shot: bool = True) -> bytes:
    if not folder.is_dir() or linked(folder):
        raise ValueError('反馈文件夹不可用。')
    buf = io.BytesIO()
    added = 0
    with zipfile.ZipFile(buf, 'w', compression=zipfile.ZIP_DEFLATED, compresslevel=6) as zf:
        for name in WHITELIST:
            if name == '截图.png' and not include_shot:
                continue
            p = folder / name
            if not p.exists() or linked(p) or not p.is_file():
                continue
            if name in SIZE_CAPS and p.stat().st_size > SIZE_CAPS[name]:
                continue
            zf.writestr(name, p.read_bytes())
            added += 1
    if added == 0:
        raise ValueError('反馈文件夹里没有可发送的内容。')
    return buf.getvalue()


def read_meta(folder: Path):
    ver = 'unknown'
    ver_file = folder / '版本.json'
    if ver_file.is_file() and not linked(ver_file):
        try:
            data = json.loads(ver_file.read_text(encoding='utf-8-sig'))
            if isinstance(data, dict):
                v = str(data.get('version') or data.get('app_version') or '').strip()
                if re.fullmatch(r'[0-9A-Za-z._-]{1,40}', v):
                    ver = v
        except (OSError, ValueError):
            pass
    fb_id = re.sub(r'[^0-9A-Za-z_-]', '', folder.name)[:48] or 'local'
    return ver, fb_id


class NoRedirect(urllib.request.HTTPRedirectHandler):
    """不跟改道：urllib 跟 301/302/303 时把 POST 换成不带附件的 GET，改道后的地址回 200 就会当成收到了。改道按服务端出错处理。"""

    def redirect_request(self, req, fp, code, msg, headers, newurl):
        return None


class Counted(io.BytesIO):
    """请求正文：记着已经被读走（写进连接）多少字节。"""
    sent = 0

    def read(self, size=-1):
        chunk = super().read(size)
        self.sent += len(chunk)
        return chunk


class SendFailed(Exception):
    def __init__(self, error, whole):
        super().__init__(str(error))
        self.error, self.whole = error, whole   # whole：整包都写进连接了（之后的错，服务器可能已经收下）


def send_zip(endpoint: str, payload: bytes, client_version: str, local_id: str, timeout: float):
    headers = {
        'Content-Type': 'application/zip',
        'Content-Length': str(len(payload)),
        'X-Feedback-Client-Version': client_version,
        'X-Feedback-Id': local_id,
    }
    # 传文件对象而不是整块 bytes：http.client 会一小块一小块（8 KB）写进连接。几 MB 的包一次整块写进 TLS 连接，
    # 在有的网络上会半路被重置（10054、bad record mac），分块写同一条路是好的。sent 记读走了多少字节，用来判断整包发完没有
    body = Counted(payload)
    req = urllib.request.Request(endpoint, data=body, method='POST', headers=headers)
    opener = urllib.request.build_opener(NoRedirect, *([urllib.request.ProxyHandler({})] if is_local(endpoint) else []))
    opener.addheaders = []
    try:
        with opener.open(req, timeout=timeout) as resp:
            return resp.status, resp.read()
    except urllib.error.HTTPError:
        raise
    except (urllib.error.URLError, socket.timeout, TimeoutError, OSError, http.client.HTTPException) as e:   # a reply cut short (IncompleteRead) too
        # urllib 只把连接和发请求阶段的错包成 URLError；等回应、读回应时的错原样抛出，那时整包已经发完
        raise SendFailed(e, not isinstance(e, urllib.error.URLError) or body.sent >= len(payload))


def failure_kind(f: 'SendFailed') -> str:
    """没拿到回应的几种情况分开记。只有 cut（整包还没发完就被断开）可以放心重发：服务器只在收完整包后才存。"""
    e = f.error
    r = e.reason if isinstance(e, urllib.error.URLError) else e
    if f.whole:
        return 'noreply'
    if isinstance(r, ssl.SSLCertVerificationError):
        return 'cert'
    if isinstance(r, (socket.timeout, TimeoutError)):
        return 'timeout'
    if isinstance(r, (ConnectionResetError, ConnectionAbortedError, BrokenPipeError, ssl.SSLError)):
        return 'cut'
    return 'offline'


def main(argv=None, env=None) -> int:
    env = os.environ if env is None else env
    ap = argparse.ArgumentParser()
    ap.add_argument('folder')
    ap.add_argument('--endpoint', default='')
    ap.add_argument('--timeout', type=float, default=0)
    args = ap.parse_args(argv)

    cfg = load_config(env)
    endpoint = (args.endpoint or cfg.get('endpoint') or '').strip()
    timeout = args.timeout if args.timeout > 0 else float(cfg.get('timeout') or 60)

    if not endpoint:
        return emit('还没配置反馈接收地址，已留在本机。', 2, 'no_endpoint')
    if not (endpoint.startswith('https://') or is_local(endpoint)):
        return emit('反馈接收地址只接受 https，已留在本机。', 2, 'not_https')

    checking = any(env.get(k) for k in ('CREATOR_SMOKE', 'CREATOR_HIDDEN', 'CREATOR_CHECK_DIR')) or env.get('CREATOR_FAKE_ONLY') == '1'
    if checking and not is_local(endpoint):
        return emit('测试模式下不发往线上反馈服务器，已留在本机。', 2, 'checking')

    folder = Path(args.folder)
    dropped_shot = False
    try:
        payload = pack_folder(folder, include_shot=True)
        shot = folder / '截图.png'
        if len(payload) > MAX_ZIP_BYTES and shot.is_file() and not linked(shot):   # 没有截图可去时不说去掉了截图
            payload = pack_folder(folder, include_shot=False)
            dropped_shot = True
        if len(payload) > MAX_ZIP_BYTES:
            return emit('这条反馈超过 5 MB 发不出去，已留在本机。', 4, 'too_big', shot_dropped=dropped_shot)
    except ValueError as e:   # pack_folder 自己的两句固定说法，不带路径
        return emit(str(e), 4, 'bad_folder', shot_dropped=dropped_shot)
    except OSError:   # 系统报错里带着本机路径，不打出来
        return emit('反馈文件夹里的文件读不出来，已留在本机。', 4, 'bad_folder', shot_dropped=dropped_shot)

    ver, local_id = read_meta(folder)
    started = time.monotonic()
    for attempt in range(3):
        try:
            status, raw = send_zip(endpoint, payload, ver, local_id, timeout)
            break
        except urllib.error.HTTPError as e:
            status = e.code
            try:
                raw = e.read() or b''
            except (OSError, http.client.HTTPException):
                raw = b''
            break
        except SendFailed as f:
            why = failure_kind(f)
            # 整包还没发完就被断开：服务器没存，等一下重发。软件那边 90 秒后会结束这个脚本，过了 45 秒不再重发
            if why == 'cut' and attempt < 2 and time.monotonic() - started < 45:
                time.sleep(1 + attempt)
                continue
            words = {'timeout': '连反馈服务器超时，已留在本机，稍后点「补发」。',
                     'cut': '发到一半连接被断开，试了 %d 次还是不行，已留在本机，稍后点「补发」。' % (attempt + 1),
                     'noreply': '整包发出去了但没等到服务器回应，可能已经收到，已留在本机。',
                     'cert': '反馈服务器的证书对不上（可能是代理或系统时间不对），已留在本机。'}
            return emit(words.get(why, '连不上反馈服务器，已留在本机，稍后点「补发」。'), 2, why, shot_dropped=dropped_shot)

    if 200 <= status < 300:
        msg, fb_id = '反馈已收到。', None
        try:
            body = json.loads(raw.decode('utf-8'))
            if isinstance(body, dict) and isinstance(body.get('message'), str) and body['message'].strip():
                msg = body['message'].strip()[:200]
            if isinstance(body, dict) and isinstance(body.get('id'), str) and ID_RE.fullmatch(body['id']):
                fb_id = body['id']
        except (ValueError, UnicodeDecodeError):
            pass
        if dropped_shot:
            msg += '（原截图太大，已自动去掉截图发出）'
        return emit(msg, 0, 'ok', fb_id, dropped_shot)
    if status == 429:
        return emit('今天发出的反馈到上限了，已留在本机，明天点「补发」。', 3, 'rate_limited', shot_dropped=dropped_shot)
    if status == 413:
        try:
            error = json.loads(raw)
        except (ValueError, RecursionError):
            error = None
        if isinstance(error, dict) and error.get('error') == 'conversation_too_large':
            return emit('这份完整对话超过 8 MB，不能附在反馈里，也不会截断发送。你可以取消勾选再发反馈，需要留底时回项目页用「复制完整对话」。', 4, 'conversation_too_large', shot_dropped=dropped_shot)
    if status in (400, 413):
        return emit('这条反馈太大或格式不对发不出去，已留在本机。', 4, 'rejected', shot_dropped=dropped_shot)
    return emit('反馈服务器这会儿出错，已留在本机，稍后点「补发」。', 5, 'server', shot_dropped=dropped_shot)


if __name__ == '__main__':
    raise SystemExit(main())
