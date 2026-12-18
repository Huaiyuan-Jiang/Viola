"""平台取数这一步做成可换的：每个取数通道是 FETCHERS 里的一个函数，收一条跟踪记录和通道设置，回 {播放、点赞…}。
现在只有两个：local（本机上一个返回 JSON 的小服务，测试用假的，也可以是用户自己架的导出网关）和 douyin（还没做，说明要什么）。
以后接真平台，在这里加一个函数并登记，别的文件不用动。"""
import http.client
import ipaddress
import json
import math
import time
import urllib.error
import urllib.parse
import urllib.request

FIELDS = ('plays', 'likes', 'comments', 'shares', 'favorites', 'completion_rate', 'avg_watch_seconds', 'followers_gained')
MAX_BODY = 1_000_000
TIMEOUT = 10
DEADLINE = 30   # 整个取一次数最多这么多秒：一直一小段一小段往外挤的服务，单看每次读的超时是拦不住的
MAX_NUMBER = 10 ** 12


class NotReady(Exception):
    """这个取数通道还没做，文字说明要什么。"""


class Failed(Exception):
    """取数没成，文字说明原因。"""


class _NoRedirect(urllib.request.HTTPRedirectHandler):
    def redirect_request(self, *args, **kwargs):
        return None


def loopback(host):
    if host in ('localhost',):
        return True
    try:
        return ipaddress.ip_address(host.strip('[]')).is_loopback
    except ValueError:
        return False


def get_json(url):
    parts = urllib.parse.urlsplit(url)
    if parts.scheme != 'http' or not parts.hostname or not loopback(parts.hostname):
        raise Failed('这个取数通道只连这台电脑自己（127.0.0.1 或 localhost）上的小服务，不连别的地址，也不走 https。')
    opener = urllib.request.build_opener(_NoRedirect, urllib.request.ProxyHandler({}))
    end, data = time.monotonic() + DEADLINE, b''
    try:
        with opener.open(url, timeout=TIMEOUT) as answer:
            while len(data) <= MAX_BODY:
                chunk = answer.read1(min(65536, MAX_BODY + 1 - len(data)))   # read1：有多少先给多少，不等凑满，才查得到时间
                if not chunk:
                    break
                data += chunk
                if time.monotonic() > end:
                    raise Failed(f'服务回得太慢，等了 {DEADLINE} 秒还没回完，不等了。')
    except urllib.error.HTTPError as error:
        raise Failed(f'服务回了 {error.code}，没取到数。') from None
    except (urllib.error.URLError, OSError, ValueError, http.client.HTTPException):   # 回的不是 HTTP、回到一半断了，也是这一句
        raise Failed('连不上那个本机的小服务，或者它回的不是正常的网页回答，没取到数。先确认它开着、地址和端口写对了。') from None
    if len(data) > MAX_BODY:
        raise Failed('服务回的东西太大，不收。')
    try:
        got = json.loads(data.decode('utf-8'))
    except (ValueError, RecursionError):
        raise Failed('服务回的不是 JSON，读不了。') from None
    if not isinstance(got, dict):
        raise Failed('服务回的 JSON 不是一个对象，读不了。')
    return got


def clean(got):
    """只留认识的字段，要是数。播放等必须是非负整数；完播率 0 到 1。缺的字段不写，不假装是 0。"""
    out = {}
    for name in FIELDS:
        value = got.get(name)
        if value is None:
            continue
        if isinstance(value, bool) or not isinstance(value, (int, float)) or not math.isfinite(value) or not 0 <= value <= MAX_NUMBER:
            raise Failed(f'服务回的 {name} 不是一个正常的数，这一条不记。')
        if name == 'completion_rate' and value > 1:
            raise Failed('服务回的 completion_rate 要写成 0 到 1 之间的小数（35% 写 0.35）。')
        out[name] = value if name in ('completion_rate', 'avg_watch_seconds') else int(value)
    if 'plays' not in out:
        raise Failed('服务回的里面没有 plays（播放量），这一条不记。')
    return out


def local(track, site):
    if not site:
        raise NotReady('local 通道要写 --site，例如 --site http://127.0.0.1:8765 （服务回 /stats/<作品编号> 的 JSON）。')
    return clean(get_json(site.rstrip('/') + '/stats/' + urllib.parse.quote(track['id'], safe='')))


def douyin(track, site):
    raise NotReady('抖音创作者后台取数要用户的登录态，软件还没有接。办法一：用户从创作者后台导出表格放进项目，运行 metrics import；'
                   '办法二：用户自己有取数脚本，让它在本机起一个返回 JSON 的小服务，再用 --via local --site 地址。真接抖音时在 fetch.py 里加一个函数。')


FETCHERS = {'local': local, 'douyin': douyin}
