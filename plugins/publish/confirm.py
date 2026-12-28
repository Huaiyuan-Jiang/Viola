from collections import namedtuple
import hashlib
import json
import time
from urllib.parse import urlsplit

from . import ledger, said, veto
from .checks import Wait


def target(cfg):
    # 不把登录资料写进发布单。账号别名不变时，显示名、编号或投稿分区也不能悄悄换掉。
    keys = ('页面上的账号名', '账号编号', '分区', '站点地址', '资料文件夹', 'Cookie文件', '浏览器')
    fields = [str(cfg.get(k) or '').strip() for k in keys]
    return hashlib.sha256(json.dumps(fields, ensure_ascii=False).encode()).hexdigest()


NAME_ONLY = '_只核了名字'   # 发布时临时放进账号设置里的一个函数：页面没给账号编号就叫它


class NameOnly:
    """页面没给账号编号，只能核对名字。头一次停下来问用户，用户认了就记在用户文件夹里，以后照常发，但每次都写明。"""

    def __init__(self, work, mod, cfg, ask=True):
        self.work, self.name, self.ask, self.seen = work, str(cfg.get('页面上的账号名') or '').strip(), ask, False
        base = ledger.folder(work)
        self.path = base.parent / '只核名字.json' if base is not None else None
        # 换了昵称、换了登录资料，就是另一个账号，要重新问
        who = [mod.NAME, self.name, str(cfg.get('资料文件夹') or ''), str(cfg.get('Cookie文件') or '')]
        self.key = hashlib.sha256(json.dumps(who, ensure_ascii=False).encode()).hexdigest()
        self.numbered = bool(str(cfg.get('账号编号') or '').strip())
        self.question, row = said.account(mod, self.name), self.rows().get(self.key)
        self.row = row if isinstance(row, dict) else {}
        asked = self.row.get('asked')
        if isinstance(asked, (int, float)):
            is_so, t = veto.last(work, self.question, asked)
            if t > (self.row.get('said_at') or 0):   # 认过以后又说不对的，也记下来，重新问
                self.row.update(ok=is_so, said_at=t)
                self.keep()
        self.ok = self.row.get('ok') is True and 'said_at' in self.row

    def rows(self):
        try:
            got = json.loads(self.path.read_text(encoding='utf-8'))
            return got if isinstance(got, dict) else {}
        except (OSError, ValueError, AttributeError, RecursionError):
            return {}

    def keep(self):
        return self.path is not None and ledger._put(self.path, dict(self.rows(), **{self.key: self.row}))

    def line(self):
        return '' if self.numbered or not (self.seen or self.row) else f'账号核对：页面没给账号编号，只核了名字「{self.name}」。'

    def __call__(self):
        self.seen = True
        if not self.ask or self.ok:
            return
        self.row['asked'] = asked = self.row.get('asked') if isinstance(self.row.get('asked'), (int, float)) else time.time()
        kept = self.keep()
        raise Wait(f'没有发，等用户确认：页面没给账号编号，只核了名字「{self.name}」。要是还有别的账号也叫这个名字，软件分不出来。\n'
                   + veto.how(self.question, '可以', veto.last(self.work, self.question, asked, whoever=True)[0], '然后重新运行同一条命令。'
                              + ('用户认过以后，这个账号不再问。' if kept else '（用户文件夹写不进去，这次记不住，请用户查一下那个文件夹。）')) + '发布按钮没点过，什么都没发出去。')


def account(page, site, cfg, expect=None):
    actual, wanted = urlsplit(page.pg.url), urlsplit(site)
    if (actual.scheme, actual.netloc) != (wanted.scheme, wanted.netloc):
        page.stop('核对平台', '发布网站变了，请重新确认。')
    name = expect or cfg.get('页面上的账号名')
    current = page.pg.locator('[data-current-account]:visible, header .user-name:visible, header .uname:visible, '
                              'header [class*="userName"]:visible, header [class*="nickname"]:visible, '
                              '[class*="header"] [class*="user-name"]:visible, [class*="header"] [class*="uname"]:visible')
    if not name or current.count() != 1 or current.inner_text().strip() != name:
        page.stop('核对账号', '无法确认当前登录账号，请在创作者中心核对后再试。')
    uid = current.get_attribute('data-uid') or current.get_attribute('data-account-id')
    if not isinstance(uid, str):
        uid = ''
    expected = str(cfg.get('账号编号') or getattr(page, '_account_id', '') or '')
    if expected and expected != uid:
        page.stop('核对账号', '登录账号的编号变了，请重新确认。')
    if not uid and not expected and callable(cfg.get(NAME_ONLY)):
        cfg[NAME_ONLY]()
    page._account_id = uid


def choose(page, kind, selector, name):
    field = page.find(kind, page.pg.get_by_text('请选择' + kind, exact=True), kind).element_handle()
    field.click()
    page.pause(800)
    options = page.pg.locator(selector)
    exact = [i for i in range(options.count()) if options.nth(i).inner_text().strip() == name]
    if len(exact) != 1:
        page.stop(kind, f'找不到唯一的「{name}」，请核对{kind}。')
    choice = options.nth(exact[0]).element_handle()
    if choice.inner_text().strip() != name:
        page.stop(kind, f'{kind}选项变了，请重新确认。')
    choice.click()
    page.pause(600)
    page.selections = getattr(page, 'selections', []) + [(kind, field, name)]
    choices_kept(page)


def choices_kept(page):
    for kind, field, name in getattr(page, 'selections', []):
        if not field.is_visible() or field.inner_text().strip() != name:
            page.stop(kind, f'{kind}和发布单不一致，请重新确认。')


def text(page, sheet, bili):
    pg = page.pg
    box = pg.get_by_placeholder('请输入稿件标题' if bili else '填写作品标题')
    editor = page.find('简介', pg.locator('[contenteditable=true]'), '简介输入框')
    expected = sheet['desc']
    if not bili:
        expected += ' ' + ' '.join('#' + t for t in sheet['topics'])
    if box.input_value() != sheet['title'] or editor.inner_text().rstrip() != expected.rstrip():
        page.stop('标题和简介', '标题、简介或话题与发布单不一致，请重新确认。')
    if bili:
        tags = pg.locator('.tag:visible, .tag-item:visible, [data-tag]:visible').all_inner_texts()
        if [s.strip() for s in tags] != sheet['topics'] or pg.get_by_placeholder('按回车键Enter创建标签').input_value():
            page.stop('标签', '标签与发布单不一致，请重新确认。')


def upload_video(page, path):
    control = page.pg.locator('input[type=file]').first.element_handle()
    control.set_input_files(path, timeout=60000)
    page.video = control.evaluate_handle('input => input.files[0]')


def review(page, site, cfg, sheet, bili):
    account(page, site, cfg)
    choices_kept(page)
    text(page, sheet, bili)
    if not page.pg.evaluate('file => !!file && document.querySelector("input[type=file]")?.files[0] === file', page.video):
        page.stop('核对成片', '网页上的成片变了或无法确认，请重新选择。')


Reservation = namedtuple('Reservation', 'check cancel')


def final_review(page, site, cfg, sheet, bili, schedule, before_click):
    reservation = before_click()
    try:
        review(page, site, cfg, sheet, bili)
        if sheet.get('at'):
            schedule()
        if isinstance(reservation, Reservation):
            reservation.check()
    except Exception:
        if isinstance(reservation, Reservation):
            reservation.cancel()
        raise
