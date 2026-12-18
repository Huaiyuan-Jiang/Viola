"""B 站：本机限制、登录状态、走创作中心页面投稿或定时、查稿件管理页里的状态。照 p_douyin.py 的样子，对外的名字一样。

B 站开放平台的投稿接口要单独申请，这一步和抖音一样走页面。页面上的元素是照公开的页面文字猜的，没有在真页面上跑过，只对着本机的假页面试过；
真页面改过版，会在某一步停下并截图，不会乱点。页面公共的小帮手（停下、截图、起浏览器）直接用 p_douyin.py 里的。"""
import time

from .checks import Bad
from .p_douyin import Page, Stop, checked_site, day, own_path, session
from . import p_douyin

NAME = 'bilibili'
LABEL = 'B 站'
ALIASES = ('B站', 'b站', 'bilibili', 'B 站')
READY = True
SITE = 'https://member.bilibili.com'
HOME, UPLOAD, MANAGE = '/platform/home', '/platform/upload/video/frame', '/platform/upload-manager/article'
LIMITS = dict(title_max=80, desc_max=2000, topic_max=20, topics_max=10, topics_min=1, video_min_seconds=1, video_max_minutes=600, video_max_gb=8,
              cover_min_side=720, schedule_min_minutes=120, schedule_max_days=15)
LOGIN_COOKIES = ('SESSDATA', 'bili_jct', 'DedeUserID')
SOON = 7
FORM_MS = 120000
UPLOAD_S = 1500
SCHEDULE_FIELD = '选择发布时间'   # 定时时间框的占位字


def site(cfg):
    """站点地址只许 B 站官方域名（https）或本机（测试用）：写法的卡法和抖音共用一份（p_douyin.checked_site）。"""
    return checked_site(cfg, SITE, 'bilibili.com', 'B 站')


def cookie_rows(cfg, tmp):
    """只读 Cookie 的名字和到期时间，不读值。回 ([(名字, 到期的 unix 秒，0 表示会话 Cookie)], 读不到的原因)。"""
    return p_douyin.cookie_rows(cfg, tmp, 'bilibili.com', LOGIN_COOKIES, 'cookies_copy_bili.sqlite')


def login_state(cfg, tmp, at=None):
    """不打开浏览器，只看 Cookie 的到期时间。回 dict(state=ok|unknown|expired|missing, days, why)。"""
    profile, cookie_file = own_path(cfg, '资料文件夹'), own_path(cfg, 'Cookie文件')
    if not profile and not cookie_file:
        return dict(state='missing', days=None, why='账号设置里没写「资料文件夹」，不知道登录资料放在哪。')
    if profile and not profile.is_dir() and not cookie_file:
        return dict(state='missing', days=None, why='资料文件夹还不存在，这个账号还没在这台电脑上登录过。')
    rows, why = cookie_rows(cfg, tmp)
    if not rows:
        return dict(state='missing' if not why else 'unknown', days=None, why=why or '资料文件夹里没找到 B 站的登录 Cookie，这个账号还没登录，或者已经退出了。')
    at = at or time.time()
    dated = [exp for _n, exp in rows if exp]
    if not dated:
        return dict(state='unknown', days=None, why='登录用的是会话 Cookie，没有到期日，只有打开页面才知道还在不在。')
    last = max(dated)
    if last <= at:
        return dict(state='expired', days=0, why=f'登录在 {day(last) or "很早以前"} 到期了。')
    return dict(state='ok', days=int((last - at) // 86400), why='')


def check_account(cfg):
    """B 站投稿一定要选分区：账号设置里要写，准备发布单时就查，不等到真发才发现。"""
    if not isinstance(cfg.get('分区'), str) or not cfg['分区'].strip():
        raise Bad('B 站投稿一定要选分区。请用户在 发布账号.json 这个账号里加一项「分区」，写投稿页上分区的名字（比如「知识」），再重新准备。')


def login_howto(cfg):
    return (f'登录要用户本人扫码，插件不弹窗口等人。请用户在这台电脑上用浏览器（{cfg.get("浏览器", "chrome")}）打开账号设置里写的「资料文件夹」对应的用户资料，'
            f'访问 {site(cfg)} 扫码登录一次，然后关掉浏览器，再重发这条命令。')


# ---------- 页面 ----------

def on_login_page(page):
    text = page.body()
    return '/login' in page.pg.url or '扫码登录' in text or '密码登录' in text or '短信登录' in text


def open_home(page, cfg, expect):
    page.pg.goto(site(cfg) + HOME, wait_until='domcontentloaded', timeout=60000)
    page.pause(1500)
    if on_login_page(page):
        page.stop('登录', '页面停在登录页：登录已经失效。' + login_howto(cfg))
    if expect:
        try:
            page.pg.get_by_text(expect, exact=True).first.wait_for(state='attached', timeout=20000)
        except page.timeout_error:
            page.stop('核对账号', f'页面上没看到账号名「{expect}」，登录的可能是别的账号。为了不发错号，停下。')


def row_of(page, title):
    cell = page.pg.get_by_text(title, exact=True)
    if not cell.count():
        return None
    cell = cell.first
    for up in ('xpath=../..', 'xpath=../../..'):
        text = cell.locator(up).inner_text()
        if any(w in text.replace(title, ' ') for w in ('审核', '开放浏览', '未通过', '定时', '仅自己可见')):   # 标题自己带的字不算：标题叫「审核流程教程」，第一层就有「审核」，状态那一栏还在更外面一层
            return text
    return cell.locator('xpath=../..').inner_text()


def read_state(text, title=''):
    """稿件管理页那一行的文字归成 rejected、reviewing、scheduled、published。认不出就回 unknown。
    标题自己的字不算：标题叫「定时发布技巧」的稿件，不能因为行里有「定时」两个字就被认成定时的。"""
    text = text.replace(title, ' ') if title else text
    for word, state in (('未通过', 'rejected'), ('审核中', 'reviewing'), ('定时', 'scheduled'), ('开放浏览', 'published'), ('已发布', 'published')):
        if word in text:
            return state
    return 'unknown'


def look_up(page, cfg, title):
    page.pg.goto(site(cfg) + MANAGE, wait_until='domcontentloaded', timeout=60000)
    page.pause(3000)
    if on_login_page(page):
        page.stop('登录', '稿件管理页停在登录页：登录已经失效。' + login_howto(cfg))
    return row_of(page, title)


def check_login_live(cfg, shots):
    """打开创作中心首页，看登录还在不在、是不是对的账号。只读，不点任何东西。"""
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
    """从投稿页一路填到「立即投稿」按钮前。files 是本机绝对路径：video、cover_h（B 站只用横封面，竖封面本机检查过但不上传）。"""
    pg = page.pg
    pg.goto(site(cfg) + UPLOAD, wait_until='domcontentloaded', timeout=60000)
    try:
        pg.wait_for_selector('input[type=file]', state='attached', timeout=60000)
    except page.timeout_error:
        page.stop('上传', '投稿页上没有选择视频的框。多半是平台改版了。')
    pg.locator('input[type=file]').first.set_input_files(files['video'], timeout=60000)
    say('视频已交给上传框')
    page.find('等表单', pg.get_by_placeholder('请输入稿件标题'), '稿件标题输入框（视频传上去后才出现）', FORM_MS)
    page.pause(1500)
    for word in ('我知道了', '知道了'):
        item = pg.get_by_text(word, exact=True)
        if item.count() and item.first.is_visible():
            item.first.click()
    box = page.find('标题', pg.get_by_placeholder('请输入稿件标题'), '稿件标题输入框')
    box.fill(sheet['title'])
    editor = page.find('简介', pg.locator('[contenteditable=true]'), '简介输入框')
    editor.click()
    pg.keyboard.type(sheet['desc'], delay=8)
    tags = page.find('标签', pg.get_by_placeholder('按回车键Enter创建标签'), '标签输入框')
    for tag in sheet['topics']:
        tags.click()
        pg.keyboard.type(tag, delay=20)
        pg.keyboard.press('Enter')
        page.pause(400)
    got = pg.locator('body').inner_text(timeout=15000)
    lost = [t for t in sheet['topics'] if t not in got]
    if box.input_value() != sheet['title'] or lost:
        page.stop('标题和标签', f'填完回读不对：标题={box.input_value()!r}，缺的标签={lost}。')
    say('标题、简介、标签已填')
    page.find('分区', pg.get_by_text('请选择分区'), '「请选择分区」').click()
    page.pause(600)
    page.find('分区', pg.locator('.select-option:visible', has_text=cfg['分区'].strip()), f'分区「{cfg["分区"].strip()}」').click()
    page.pause(500)
    if '请选择分区' in page.body():
        page.stop('分区', '选了分区，页面上分区一栏还是没选上。')
    say('分区已选')
    if sheet.get('collection'):
        page.find('合集', pg.get_by_text('请选择合集'), '「请选择合集」').click()
        page.pause(600)
        page.find('合集', pg.locator('.select-option:visible', has_text=sheet['collection']), f'合集「{sheet["collection"]}」').click()
        page.pause(500)
        say('合集已选')
    page.find('封面', pg.get_by_text('更换封面', exact=True), '「更换封面」').click()
    page.pause(1200)
    slot = page.find('封面', pg.locator('.cover-upload').locator('visible=true'), '封面上传位')
    try:
        with pg.expect_file_chooser(timeout=12000) as chooser:
            slot.last.click(force=True)
    except page.timeout_error:
        page.stop('封面', '点了封面上传位，没有弹出选文件的框。')
    chooser.value.set_files(files['cover_h'])
    page.pause(2000)
    page.find('封面完成', pg.get_by_role('button', name='完成', exact=True), '封面窗口的「完成」按钮').click()
    page.pause(1500)
    say('封面已传')
    if sheet['ai']:
        page.find('AI声明', pg.get_by_text('请选择创作声明'), '「请选择创作声明」').click()
        page.pause(600)
        option = pg.locator('.select-option:visible', has_text='AI')   # 只认眼下展开着的这一个下拉里的：收起着的合集下拉里也可能有名字带「AI」的合集，不加 :visible 会先点到它
        page.find('AI声明', option, '写着「AI」的声明选项').click()
        page.pause(500)
        if '请选择创作声明' in page.body():
            page.stop('AI声明', '选了声明选项，页面上创作声明一栏还是没选上。')
        say('已勾 AI 生成声明')
    if sheet.get('at'):
        p_douyin.set_schedule(page, sheet['at'], SCHEDULE_FIELD)   # 按 Escape 关日期框，不再点固定坐标（曾点到「立即发布」）
        say(f'定时 {sheet["at"]} 已填')
    deadline = time.time() + UPLOAD_S
    while time.time() < deadline:
        body = page.body()
        if '上传完成' in body and '上传中' not in body:
            break
        page.pause(2500)
    else:
        page.stop('等上传', f'等了 {UPLOAD_S // 60} 分钟，视频还没传完。')
    page.pause(1000)
    say('视频传完，表单填好')


def publish(cfg, sheet, files, shots, send, before_click, say=lambda _m: None):
    """send 为假时只填表不点投稿（预检）。before_click() 在点按钮前调用，让调用方先记「正在发」。
    回 dict(state=published|reviewing|scheduled|unknown|dry, text, shot)；某一步走不通抛 Stop。"""
    check_account(cfg)
    with session(cfg) as ctx:
        page = Page(ctx.new_page(), shots, sheet['id'])
        page.pg.set_default_timeout(18000)
        try:
            open_home(page, cfg, cfg.get('页面上的账号名'))
            say('账号核对过')
            if look_up(page, cfg, sheet['title']) is not None:
                page.stop('查重', f'稿件管理页里已经有标题完全一样的「{sheet["title"]}」，为了不重复发，停下。是不是已经发过了？用 状态 --live 看。')
            fill_form(page, cfg, sheet, files, say)
            page.shot('发布前')
            button = page.find('投稿', page.pg.get_by_role('button', name='立即投稿', exact=True), '「立即投稿」按钮')
            if sheet.get('at'):
                p_douyin.schedule_kept(page, sheet['at'], SCHEDULE_FIELD)   # 等上传那几分钟里定时可能被改回立即发布，点之前再核
            if not send:
                return dict(state='dry', text='表单填好了，没有点投稿。', shot=f'{sheet["id"]}_发布前.png')
            if page.pg.get_by_placeholder('请输入稿件标题').input_value() != sheet['title']:
                page.stop('发布前核对', '点投稿之前读回来的标题变了，停下。')
            before_click()
            button.click()
            try:
                page.pg.wait_for_url('**/upload-manager/**', timeout=600000)
            except page.timeout_error:
                page.stop('等跳转', '点了投稿，等了 10 分钟页面没有跳到稿件管理页。发没发出去不确定，先用 状态 --live 查，不要重发。')
            page.pause(3500)
            text = row_of(page, sheet['title'])
            shot = page.shot('发布后')
            if text is None:
                return dict(state='unknown', text='跳到了稿件管理页，但还没在列表里看到这个标题。', shot=shot)
            return dict(state=read_state(text, sheet['title']), text=' '.join(text.split())[:300], shot=shot)
        except Stop:
            raise
        except page.timeout_error as error:
            page.stop('页面', f'页面操作超时：{str(error).splitlines()[0][:140]}')
