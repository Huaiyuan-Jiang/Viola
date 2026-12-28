"""抖音平台：本机限制、登录状态、走创作者中心页面发布或定时、查作品管理页里的状态。

官方开放平台有「创建视频」接口，但要单独申请权限，文档里查不到定时、AI 生成声明、合集这三项，所以这一步走页面。
页面上的做法照以前的发布脚本。这个文件没有在真页面上跑过，改版了会在某一步停下并截图。"""
import json
import math
import re
import shutil
import sqlite3
import time
from contextlib import contextmanager
from datetime import datetime, timezone
from pathlib import Path
from urllib.parse import urlsplit

from . import confirm
from .checks import Bad

NAME = 'douyin'
LABEL = '抖音'
ALIASES = ('抖音', 'douyin')
SITE = 'https://creator.douyin.com'
UPLOAD, MANAGE, HOME = '/creator-micro/content/upload', '/creator-micro/content/manage', '/creator-micro/home'
LIMITS = dict(title_max=30, desc_max=1000, topic_max=20, video_min_seconds=1, video_max_minutes=60, video_max_gb=16,
              cover_min_side=720, schedule_min_minutes=120, schedule_max_days=14)
LOGIN_COOKIES = ('sessionid', 'sessionid_ss', 'sid_tt', 'sid_guard')
SOON = 7   # 登录还剩不到这么多天就提前说
SLOW = 1.0          # 页面上各处等待的倍数，测试里调小
SCHEDULE_FIELD = '日期和时间'   # 定时时间框的占位字
FIND_MS = 15000     # 找一个按钮最多等多久
FORM_MS = 120000    # 视频传上去后等表单出现最多多久
UPLOAD_S = 1500     # 等视频传完最多多久（秒）


class Stop(Exception):
    """页面上某一步没走通：step 是哪一步，why 是看到了什么，shot 是截图文件名（可能没有）。"""

    def __init__(self, step, why, shot=''):
        super().__init__(why)
        self.step, self.why, self.shot = step, why, shot


ADDRESS = re.compile(r'(https?)://([A-Za-z0-9](?:[A-Za-z0-9.-]*[A-Za-z0-9])?|\[::1\])(:\d{1,5})?(/[^\s\\?#@]*)?')


def checked_site(cfg, default, domain, label):
    """站点地址只许官方域名（https）或本机（测试用）：成员改得到配置时，登录资料不会被带去陌生网站。
    Python 和浏览器认地址的办法不一样：「https://陌生.com\\@官方.com」Python 认成官方，浏览器把反斜杠当斜杠、打开的是陌生.com，
    所以不只看主机名，整条地址的写法先卡死：不许有反斜杠、空白、@、问号、井号，端口要在 1 到 65535。"""
    url = str(cfg.get('站点地址') or default).rstrip('/')
    m = ADDRESS.fullmatch(url)
    host = (m.group(2) if m else '').strip('[]').lower()
    local = bool(m) and m.group(1) == 'http' and host in ('127.0.0.1', 'localhost', '::1')
    official = bool(m) and m.group(1) == 'https' and (host == domain or host.endswith('.' + domain))
    port_ok = not (m and m.group(3)) or 0 < int(m.group(3)[1:]) < 65536
    if not (local or official) or not port_ok:
        shown = ' '.join(url.split())[:80]
        raise Bad(f'站点地址 {shown} 不是{label}官方的 https 地址（{domain} 及其子域名），没有打开，登录资料也没有带过去。请用户核对 发布账号.json 里的「站点地址」。')
    return url


def site(cfg):
    return checked_site(cfg, SITE, 'douyin.com', '抖音')


LATEST_EXPIRY = 7258118400   # 2200 年。比这更晚的到期日（以及 Infinity、nan）不是真的，当没有到期日


def real_expiry(exp):
    """Cookie 文件或库里的到期日变成 unix 秒；不是正常的数、或晚于 2100 年，就当会话 Cookie（0）。"""
    ok = isinstance(exp, (int, float)) and not isinstance(exp, bool) and math.isfinite(exp) and 0 < exp < LATEST_EXPIRY
    return float(exp) if ok else 0


def sqlite_expiry(exp):
    """浏览器 Cookie 库里的到期日（1601 年起的微秒）变成 unix 秒。小得换算出来是负数的是早就过期了（记成 1 秒，算「过期」，不是「会话」）。"""
    if not isinstance(exp, (int, float)) or isinstance(exp, bool) or not math.isfinite(exp):
        return 0
    moment = exp / 1e6 - 11644473600
    return real_expiry(moment) or (1.0 if moment <= 0 else 0)


def own_path(cfg, key):
    """账号设置里写路径的那几项：写的不是文字（数字、列表）就当没写。"""
    raw = cfg.get(key)
    return Path(raw) if isinstance(raw, str) and raw.strip() and '\x00' not in raw else None


def cookie_rows(cfg, tmp, domain='douyin.com', logins=None, copy_name='cookies_copy.sqlite'):
    """只读 Cookie 的名字和到期时间，不读值。回 ([(名字, 到期的 unix 秒，0 表示会话 Cookie)], 读不到的原因)。"""
    logins = LOGIN_COOKIES if logins is None else logins
    rows, why = [], ''
    jf = own_path(cfg, 'Cookie文件')
    try:
        found = jf is not None and jf.is_file()
    except OSError:
        found = False
    if found:
        try:
            data = json.loads(jf.read_text(encoding='utf-8-sig'))
            for x in data if isinstance(data, list) else data.get('cookies', []):
                if x.get('name') in logins:
                    rows.append((x['name'], real_expiry(x.get('expires'))))
        except (OSError, ValueError, AttributeError, TypeError, RecursionError):
            why = 'Cookie 文件读不出来。'
    profile = own_path(cfg, '资料文件夹')
    for rel in ('Default/Network/Cookies', 'Default/Cookies'):
        db = profile / rel if profile else None
        try:
            if not db or not db.is_file():
                continue
        except OSError:
            continue
        copy = Path(tmp) / copy_name
        try:
            copy.parent.mkdir(parents=True, exist_ok=True)   # 草稿区建不出来（被占着、是个文件）说「读不了」，不抛调用栈
            shutil.copyfile(db, copy)
            con = sqlite3.connect(f'file:{copy.as_posix()}?mode=ro', uri=True)
            try:
                for name, exp, has in con.execute(f"select name, expires_utc, has_expires from cookies where host_key like '%{domain}'"):
                    if name in logins:
                        rows.append((name, sqlite_expiry(exp) if has and isinstance(exp, (int, float)) and exp else 0))
            finally:
                con.close()
        except (OSError, sqlite3.Error):
            why = why or '资料文件夹里的 Cookie 库读不了（多半是浏览器正开着，占着它）。'
        finally:
            try:
                copy.unlink(missing_ok=True)
            except OSError:
                pass
        break
    return rows, why


def day(moment):
    """一个 unix 秒显示成本地的年月日；太早或太晚算不出来就回空。"""
    try:
        return f'{datetime.fromtimestamp(moment, timezone.utc).astimezone():%Y-%m-%d}'
    except (OverflowError, OSError, ValueError):
        return ''


def login_state(cfg, tmp, at=None):
    """不打开浏览器，只看 Cookie 的到期时间。回 dict(state=ok|unknown|expired|missing, days, why)。"""
    profile, cookie_file = own_path(cfg, '资料文件夹'), own_path(cfg, 'Cookie文件')
    if not profile and not cookie_file:
        return dict(state='missing', days=None, why='账号设置里没写「资料文件夹」，不知道登录资料放在哪。')
    if profile and not profile.is_dir() and not cookie_file:
        return dict(state='missing', days=None, why='资料文件夹还不存在，这个账号还没在这台电脑上登录过。')
    rows, why = cookie_rows(cfg, tmp)
    if not rows:
        return dict(state='missing' if not why else 'unknown', days=None, why=why or '资料文件夹里没找到抖音的登录 Cookie，这个账号还没登录，或者已经退出了。')
    at = at or time.time()
    dated = [exp for _n, exp in rows if exp]
    if not dated:
        return dict(state='unknown', days=None, why='登录用的是会话 Cookie，没有到期日，只有打开页面才知道还在不在。')
    last = max(dated)
    if last <= at:
        return dict(state='expired', days=0, why=f'登录在 {day(last) or "很早以前"} 到期了。')
    return dict(state='ok', days=int((last - at) // 86400), why='')


def login_howto(cfg):
    return (f'登录要用户本人扫码，插件不弹窗口等人。请用户在这台电脑上用浏览器（{cfg.get("浏览器", "chrome")}）打开账号设置里写的「资料文件夹」对应的用户资料，'
            f'访问 {site(cfg)} 扫码登录一次，然后关掉浏览器，再重发这条命令。')


# ---------- 页面 ----------

def playwright_or_say():
    try:
        from playwright.sync_api import sync_playwright, TimeoutError as PWTimeout
    except ImportError:
        raise Bad('这台电脑没装 Playwright，走不了页面这条路。请用户运行 pip install playwright 后再试（浏览器用本机已装的 Chrome 或 Edge，不用另下）。')
    return sync_playwright, PWTimeout


@contextmanager
def session(cfg):
    sync_playwright, _ = playwright_or_say()
    profile = cfg.get('资料文件夹')
    if not profile:
        raise Bad('账号设置里没写「资料文件夹」。')
    with sync_playwright() as pw:
        args = [] if cfg.get('无窗口') else ['--start-minimized']
        try:
            ctx = pw.chromium.launch_persistent_context(str(profile), channel=cfg.get('浏览器', 'chrome'), headless=bool(cfg.get('无窗口')), args=args,
                                                        viewport={'width': 1500, 'height': 1000}, timezone_id='Asia/Shanghai')
        except Exception as error:   # Playwright 的各种启动错误都只说人话
            raise Bad(f'浏览器起不来：{str(error).splitlines()[0][:160]}。多半是这个资料文件夹的浏览器还开着，或者本机没装 {cfg.get("浏览器", "chrome")}。请关掉后重试。')
        try:
            jf = cfg.get('Cookie文件')
            if jf and Path(jf).is_file():
                try:
                    data = json.loads(Path(jf).read_text(encoding='utf-8-sig'))
                    keep = ('name', 'value', 'domain', 'path', 'expires', 'httpOnly', 'secure', 'sameSite')
                    ctx.add_cookies([{k: v for k, v in x.items() if k in keep} for x in (data if isinstance(data, list) else data.get('cookies', []))])
                except (OSError, ValueError, AttributeError, TypeError):
                    pass
            yield ctx
        finally:
            ctx.close()


class Page:
    """带截图的页面小帮手：找不到就停下，不乱点。"""

    def __init__(self, pg, shots, prefix):
        self.pg, self.shots, self.prefix = pg, Path(shots), prefix
        _, self.timeout_error = playwright_or_say()

    def pause(self, ms):
        self.pg.wait_for_timeout(ms * SLOW)

    def shot(self, tag):
        self.shots.mkdir(parents=True, exist_ok=True)
        name = f'{self.prefix}_{tag}.png'
        try:
            self.pg.screenshot(path=str(self.shots / name), full_page=False)
        except Exception:
            return ''
        return name

    def stop(self, step, why):
        raise Stop(step, why, self.shot('卡在' + step))

    def find(self, step, locator, what, timeout=None):
        timeout = timeout or FIND_MS
        try:
            locator.first.wait_for(state='visible', timeout=timeout)
        except self.timeout_error:
            self.stop(step, f'页面上找不到「{what}」（等了 {timeout // 1000} 秒）。多半是平台改版了。')
        return locator.first

    def body(self):
        return self.pg.locator('body').inner_text(timeout=15000)


def on_login_page(page):
    text = page.body()
    return '/login' in page.pg.url or '扫码登录' in text or '验证码登录' in text


SCHEDULE_LABEL = '定时发布'
# 「定时发布」那个选项眼下选没选着：先认原生单选框，再认 aria-checked，再认名字里带 checked 的样式；都认不出回 null。
_SCHEDULE_ON_JS = '''l => {
  const box = l.querySelector('input[type=radio],input[type=checkbox]') || (l.htmlFor ? document.getElementById(l.htmlFor) : null);
  if (box) return box.checked;
  const aria = [l, l.closest('[role=radio]'), ...l.querySelectorAll('[aria-checked]')].find(e => e && e.hasAttribute && e.hasAttribute('aria-checked'));
  if (aria) return aria.getAttribute('aria-checked') === 'true';
  const named = [l, ...l.querySelectorAll('*')].some(e => /(^|[-_\\s])checked($|[-_\\s])/i.test(typeof e.className === 'string' ? e.className : ''));
  return named ? true : null;
}'''


def schedule_kept(page, at, placeholder):
    """核定时还在：「定时发布」仍选着、时间框还看得见、读回来的时间就是要的。不对就停下，不发。
    填完时核一次，点发布前再核一次：中间要是有什么把选项改回了「立即发布」，框里的字往往还在，只看字会把定时静默变成立即发布。"""
    pg = page.pg
    label = pg.locator('label', has_text=SCHEDULE_LABEL)
    on = label.first.evaluate(_SCHEDULE_ON_JS) if label.count() else False
    if on is False:
        page.stop('定时', f'「{SCHEDULE_LABEL}」没有选着（多半被改回了立即发布），照这样发出去就不是定时了，停下。')
    field = pg.get_by_placeholder(placeholder)
    if not field.count() or not field.first.is_visible():
        page.stop('定时', '定时的时间框不见了（多半被改回了立即发布），照这样发出去就不是定时了，停下。')
    got = field.first.input_value()
    if got != at:
        page.stop('定时', f'定时的时间填进去以后页面读回来是「{got}」，和要的 {at} 不一样（多半是平台不让选这个时间）。')


def set_schedule(page, at, placeholder, pause_ms=600):
    """选「定时发布」、填时间，按 Escape 关日期框，再核一遍。
    不用固定屏幕坐标点空白处关框：那个点落在哪要看排版、字体和缩放，可能正好点到「立即发布」把定时撤掉。"""
    pg = page.pg
    page.find('定时', pg.locator('label', has_text=SCHEDULE_LABEL), f'「{SCHEDULE_LABEL}」选项').click()
    page.pause(pause_ms)
    field = page.find('定时', pg.get_by_placeholder(placeholder), '定时的日期和时间框')
    field.click()
    pg.keyboard.press('Control+A')
    pg.keyboard.type(at, delay=25)
    pg.keyboard.press('Enter')
    page.pause(500)
    pg.keyboard.press('Escape')
    page.pause(600)
    schedule_kept(page, at, placeholder)


def open_home(page, cfg, expect):
    page.pg.goto(site(cfg) + HOME, wait_until='domcontentloaded', timeout=60000)
    page.pause(1500)
    if on_login_page(page):
        page.stop('登录', '页面停在登录页：登录已经失效。' + login_howto(cfg))
    if expect:
        confirm.account(page, site(cfg), cfg, expect)


def without_title(text, title):
    # 只去掉行首完整的片名。即使状态在前，也不能把「定时发布失败」删成「定时发布」。
    return re.sub(r'^[ \t]*' + re.escape(title) + r'(?=\s|$)', ' ', text, count=1, flags=re.M) if title else text


def row_of(page, title):
    cell = page.pg.get_by_text(title, exact=True)
    if not cell.count():
        return None
    cell = cell.first
    for up in ('xpath=../..', 'xpath=../../..'):
        text = cell.locator(up).inner_text()
        if any(w in without_title(text, title) for w in ('审核', '已发布', '未通过', '定时', '仅自己可见')):   # 标题自己带的字不算：标题叫「审核流程教程」，第一层就有「审核」，状态那一栏还在更外面一层
            return text
    return cell.locator('xpath=../..').inner_text()


def read_state(text, title='', *, bili=False):
    """作品管理页那一行的文字归成 rejected、reviewing、scheduled、published。认不出就回 unknown。
    标题自己的字不算：标题叫「定时发布技巧」的作品，不能因为行里有「定时」两个字就被认成定时的。"""
    text = without_title(text, title)
    if '未通过' in text:
        return 'rejected'
    if any(word in text for word in ('失败', '取消', '撤销', '未成功')):
        return 'unknown'
    if '审核中' in text:
        return 'reviewing'
    if '已发布' in text or (bili and '开放浏览' in text):
        return 'published'
    if re.search(r'(?:^|\s)(?:已设为|已)?定时发布(?:[ \t]+\d{1,4}[-/]\d{1,2}(?:[-/]\d{1,2})?(?:[ \t]+\d\d?:\d\d)?)?[ \t]*$', text, re.M):
        return 'scheduled'
    return 'unknown'


def list_ready(body):
    if re.search(r'加载中|正在加载|加载[.。…]|加载失败', body):
        return False
    lines = [line.strip() for line in body.splitlines() if line.strip()]
    # 状态和紧接它的日期可能分行。栏目名不算作品名，日期也不能跨过别的栏目。
    headers = {'作品管理', '稿件管理', '已发布', '开放浏览', '未通过', '审核中', '仅自己可见', '定时发布', '全部'}
    for i, line in enumerate(lines):
        if line in ('暂无作品', '暂无稿件', '暂无数据', '还没有作品'):
            return True
        if i + 1 < len(lines):
            if line in ('已发布','开放浏览','未通过','审核中','仅自己可见','定时发布'):
                line += ' ' + lines[i+1]
        if i and lines[i - 1] not in headers and re.fullmatch(
                r'(?:已发布|开放浏览|未通过|审核中|仅自己可见|定时发布)\s+\d{4}[-/]\d\d?[-/]\d\d?\s+\d\d?:\d\d(:\d\d)?', line):
            return True
    return False


def look_up(page, cfg, title):
    page.pg.goto(site(cfg) + MANAGE, wait_until='domcontentloaded', timeout=60000)
    page.pause(3000)
    if on_login_page(page):
        page.stop('登录', '作品管理页停在登录页：登录已经失效。' + login_howto(cfg))
    for _ in range(10):
        row = row_of(page, title)
        if row is not None:
            return row
        body = page.body()
        if list_ready(body):
            return row_of(page, title)
        page.pause(500)
    page.stop('查重', '作品列表还没显示完整，查不了同名作品，请稍后再试。')


def check_login_live(cfg, shots):
    """打开创作者中心首页，看登录还在不在、是不是对的账号。只读，不点任何东西。"""
    with session(cfg) as ctx:
        page = Page(ctx.new_page(), shots, '登录检查')
        page.pg.set_default_timeout(18000)
        try:
            open_home(page, cfg, cfg.get('页面上的账号名'))
        except Stop as stop:
            return dict(ok=False, step=stop.step, why=stop.why, shot=stop.shot)
        return dict(ok=True, why='')


def sheet_status(cfg, sheet, shots):
    with session(cfg) as ctx:
        page = Page(ctx.new_page(), shots, '状态')
        page.pg.set_default_timeout(18000)
        try:
            open_home(page, cfg, cfg.get('页面上的账号名'))
            text = look_up(page, cfg, sheet['title'])
        except Stop as stop:
            return dict(state='blocked', step=stop.step, why=stop.why, shot=stop.shot)
        if text is None:
            return dict(state='not_found', text='')
        return dict(state=read_state(text, sheet['title']), text=' '.join(text.split())[:300])


def fill_form(page, cfg, sheet, files, say):
    """从上传页一路填到发布按钮前。files 是本机绝对路径：video、cover_h、cover_v。"""
    pg = page.pg
    pg.goto(site(cfg) + UPLOAD, wait_until='domcontentloaded', timeout=60000)
    try:
        pg.wait_for_selector('input[type=file]', state='attached', timeout=60000)
    except page.timeout_error:
        page.stop('上传', '上传页上没有选择视频的框。多半是平台改版了。')
    confirm.account(page, site(cfg), cfg)
    confirm.upload_video(page, files['video'])
    say('视频已交给上传框')
    page.find('等表单', pg.get_by_text('设置封面'), '「设置封面」（视频传上去后才出现）', FORM_MS)
    page.pause(2000)
    for word in ('我知道了', '知道了'):
        item = pg.get_by_text(word, exact=True)
        if item.count() and item.first.is_visible():
            item.first.click()
    box = page.find('标题', pg.get_by_placeholder('填写作品标题'), '标题输入框')
    box.fill(sheet['title'])
    editor = page.find('简介', pg.locator('[contenteditable=true]'), '简介输入框')
    editor.fill('')
    editor.click()
    pg.keyboard.type(sheet['desc'] + ' ', delay=8)
    for tag in sheet['topics']:
        pg.keyboard.type('#' + tag, delay=20)
        page.pause(700)
        pg.keyboard.press('Space')
    confirm.text(page, sheet, False)
    say('标题、简介、话题已填')
    if sheet.get('collection'):
        confirm.choose(page, '合集', '.semi-select-option:visible', sheet['collection'])
        say('合集已选')
    page.find('封面', pg.get_by_text('选择封面', exact=True), '「选择封面」').click()
    page.pause(1500)

    def upload(path, step):
        slots = pg.locator('div.semi-upload[x-prompt-pos]').locator('visible=true')
        page.find(step, slots, '封面上传位')
        try:
            with pg.expect_file_chooser(timeout=12000) as chooser:
                slots.last.click(force=True)
        except page.timeout_error:
            page.stop(step, '点了封面上传位，没有弹出选文件的框。')
        confirm.account(page, site(cfg), cfg)
        chooser.value.set_files(path)
        page.pause(2500)

    upload(files['cover_v'], '竖封面')   # 先竖后横：弹窗一打开停在竖封面，先传横的会被当成竖的裁掉
    page.find('横封面', pg.get_by_text('设置横封面', exact=True), '「设置横封面」').click()
    page.pause(1200)
    upload(files['cover_h'], '横封面')
    page.find('封面完成', pg.get_by_role('button', name='完成', exact=True), '封面窗口的「完成」按钮').click()
    page.pause(2000)
    still = pg.get_by_text('设置竖封面', exact=True)
    if still.count() and still.first.is_visible():
        page.stop('封面完成', '点了「完成」，封面窗口没有关上，横竖封面可能没设全。')
    say('横竖封面已传')
    if sheet['ai']:
        page.find('AI声明', pg.get_by_text('请选择自主声明'), '「请选择自主声明」').click()
        page.pause(700)
        option = pg.locator('.semi-select-option:visible', has_text='AI').filter(has_text='生成')   # 只认眼下展开着的下拉：收起着的合集下拉里也可能有叫「AI生成…」的合集，不加 :visible 会先点到它（B 站同一个毛病）
        page.find('AI声明', option, '写着「AI 生成」的声明选项').click()
        page.pause(500)
        if '请选择自主声明' in page.body():
            page.stop('AI声明', '选了声明选项，页面上自主声明一栏还是没选上。')
        say('已勾 AI 生成声明')
    if sheet.get('at'):
        set_schedule(page, sheet['at'], SCHEDULE_FIELD, pause_ms=700)
        say(f'定时 {sheet["at"]} 已填')
    deadline = time.time() + UPLOAD_S
    while time.time() < deadline:
        body = page.body()
        if '重新上传' in body and '上传中' not in body and '取消上传' not in body:
            break
        page.pause(2500)
    else:
        page.stop('等上传', f'等了 {UPLOAD_S // 60} 分钟，视频还没传完。')
    page.pause(1500)
    if '双封面缺失' in page.body():
        page.stop('封面检测', '表单提示「横/竖双封面缺失」，封面没设全。')
    say('视频传完，表单填好')


def hand_over(page, stop):
    """交还当前标签页。等用户关掉它后再退出 Playwright，否则离开 session 就会连表单一起关掉。"""
    pg = page.pg
    if pg.is_closed() is True:
        return
    try:
        pg.bring_to_front()
        cdp = pg.context.new_cdp_session(pg)
        window = cdp.send('Browser.getWindowForTarget')
        if window['bounds']['windowState'] == 'minimized':
            cdp.send('Browser.setWindowBounds', {'windowId':window['windowId'], 'bounds':{'windowState':'normal'}})
        cdp.detach()
    except Exception:
        pass
    try:
        pg.evaluate("""() => {
          const note = document.createElement('button');
          note.type = 'button';
          note.textContent = '小薇已停止操作。请核对片子、文字、平台、账号和时间，再自行发布。不发就关掉这页。点这里收起提示。';
          note.style.cssText = 'position:fixed;top:8px;left:5%;width:90%;z-index:2147483647;background:#fff7cf;color:#222;padding:12px;cursor:pointer';
          note.addEventListener('click', e => { e.stopPropagation(); note.remove(); });
          document.body.appendChild(note);
        }""")
    except Exception:
        pass   # 网页限制插入提示时，也不能因此丢掉已填的内容
    stop.handed = True
    try:
        pg.wait_for_event('close', timeout=0)
    except Exception:
        if not pg.is_closed():
            raise


def publish(cfg, sheet, files, shots, send, before_click, say=lambda _m: None):
    """send 为假时只填表不点发布（预检）。before_click() 在点发布按钮前调用，让调用方先记「正在发」。
    回 dict(state=published|reviewing|scheduled|unknown|dry, text, shot)；某一步走不通抛 Stop。"""
    with session(cfg) as ctx:
        page = Page(ctx.new_page(), shots, sheet['id'])
        page.pg.set_default_timeout(18000)
        in_form = False
        try:
            open_home(page, cfg, cfg.get('页面上的账号名'))
            say('账号核对过')
            if look_up(page, cfg, sheet['title']) is not None:
                page.stop('查重', f'作品管理页里已经有标题完全一样的「{sheet["title"]}」，为了不重复发，停下。是不是已经发过了？用 状态 --live 看。')
            in_form = send and not cfg.get('无窗口')
            fill_form(page, cfg, sheet, files, say)
            page.shot('发布前')
            button = page.find('发布', page.pg.get_by_role('button', name='发布', exact=True), '「发布」按钮')
            if sheet.get('at'):
                schedule_kept(page, sheet['at'], SCHEDULE_FIELD)   # 等上传、传封面那几分钟里定时可能被改回立即发布，点之前再核
            confirm.review(page, site(cfg), cfg, sheet, False)
            if not send:
                return dict(state='dry', text='表单填好了，没有点发布。', shot=f'{sheet["id"]}_发布前.png')
            confirm.final_review(page, site(cfg), cfg, sheet, False,
                                 lambda: schedule_kept(page, sheet['at'], SCHEDULE_FIELD), before_click)
            in_form = False
            button.click()
            try:
                page.pg.wait_for_url('**/content/manage**', timeout=600000)
            except page.timeout_error:
                page.stop('等跳转', '点了发布，等了 10 分钟页面没有跳到作品管理页。发没发出去不确定，先用 状态 --live 查，不要重发。')
            page.pause(3500)
            text = row_of(page, sheet['title'])
            shot = page.shot('发布后')
            if text is None:
                return dict(state='not_found', text='跳到了作品管理页，但还没在列表里看到这个标题。', shot=shot)
            return dict(state=read_state(text, sheet['title']), text=' '.join(text.split())[:300], shot=shot)
        except Bad:
            raise
        except Exception as error:
            if not in_form and not (send and not cfg.get('无窗口') and isinstance(error, Stop) and error.step == '核对账号'):
                if isinstance(error, page.timeout_error):
                    page.stop('页面', '页面操作超时。')
                raise
            stop = error if isinstance(error, Stop) else Stop('核对表单', '网页上的控件已变化，没能完成核对。')
            hand_over(page, stop)
            raise stop
