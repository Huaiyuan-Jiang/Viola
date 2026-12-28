"""publish：把成片发到视频平台。命令：准备、发、状态、没发。发布是对外公开的动作：要带确认参数，并且用户在偏好文件夹的「不用问.md」里预先写明允许。"""
import argparse
import hashlib
import json
import os
import re
import stat
import shutil
import tempfile
import time
import secrets
from datetime import datetime
from pathlib import Path

from . import confirm, checks, grant, ledger, p_bilibili, p_douyin, said, veto
from .checks import Bad, Wait

USAGE = ('用法：publish 准备 --platform douyin --account 账号名 --video 成片 --title 标题 [--desc 简介] [--topics 话题1,话题2] [--collection 合集名] '
         '--cover-h 横封面 --cover-v 竖封面 --ai yes|no [--at "2030-01-01 20:00"]；'
         'publish 发 发布单 --confirm-publish [--dry]；publish 状态 [发布单] [--platform douyin] [--live]；publish 没发 发布单（用户去平台看过，确认没发出去）。'
         '「准备」只在本机检查并写发布单，不联网；「发」才真发或设定时。例如先 publish 准备 …，再 publish 发 20300101-200000-douyin --confirm-publish')
PLATFORMS = {m.NAME: m for m in (p_douyin, p_bilibili)}
FOLDER = '发布'
LIVE_STATES = ('sending', 'sent', 'scheduled', 'sent_unconfirmed')
EXIT_WAIT = 2   # 要用户做点什么（预先同意、扫码登录）才能往下，和无头模式里「等你回答」同一个码
LOOK = {'rejected': '没通过审核', 'reviewing': '审核中', 'scheduled': '已设成定时，等到点发出', 'published': '已发布（页面上没看到审核中的字样）',
        'unknown': '尚未确认发布状态，请查看页面原文', 'not_found': '作品管理页里没找到这个标题', 'blocked': '没查成'}


class Parser(argparse.ArgumentParser):
    def error(self, message):
        raise Bad(f'参数写法不对（{message}）。{USAGE}')


def parser():
    p = Parser(prog='publish', add_help=False)
    sub = p.add_subparsers(dest='cmd', required=True, parser_class=Parser)
    c = sub.add_parser('准备', add_help=False)
    c.add_argument('--platform', default='douyin')
    c.add_argument('--account', default='')
    c.add_argument('--video', required=True)
    c.add_argument('--title', required=True)
    c.add_argument('--desc', default='')
    c.add_argument('--topics', default='')
    c.add_argument('--collection', default='')
    c.add_argument('--cover-h', required=True)
    c.add_argument('--cover-v', required=True)
    c.add_argument('--ai', required=True, choices=('yes', 'no'))
    c.add_argument('--at', default='')
    s = sub.add_parser('发', add_help=False)
    s.add_argument('sheet')
    s.add_argument('--confirm-publish', action='store_true')
    s.add_argument('--dry', action='store_true')
    s.add_argument('--now', action='store_true')
    t = sub.add_parser('状态', add_help=False)
    t.add_argument('sheet', nargs='?', default='')
    t.add_argument('--platform', default='')
    t.add_argument('--live', action='store_true')
    n = sub.add_parser('没发', add_help=False)
    n.add_argument('sheet')
    q = sub.add_parser('question', add_help=False)   # 台子用的：这张单的卡上写什么（plugin.json 的 order_mark）
    q.add_argument('sheet')
    return p


def inside(work, raw, what):
    """路径要在项目文件夹里：免得把项目外的东西发出去。"""
    path = Path(raw)
    path = (path if path.is_absolute() else work / path).resolve()
    if work.resolve() != path and work.resolve() not in path.parents:
        raise Bad(f'{what}要在项目文件夹里面：{raw}。先把它复制进项目再用。')
    if any(part.startswith('.') for part in path.relative_to(work.resolve()).parts):
        raise Bad(f'{what}不能放在 .creator 这类点开头的内部文件夹里：{raw}。放进项目的普通文件夹再用。')
    if not path.is_file():
        raise Bad(f'{what}不存在或不是文件：{raw}。')
    return path


def platform_of(name):
    mod = PLATFORMS.get(name)
    if not mod:
        raise Bad(f'不认识平台 {name}。现在有：{"、".join(PLATFORMS)}。')
    if not getattr(mod, 'READY', True):
        raise Bad(f'{mod.LABEL}这一家还没做（只留了位置）。现在只能发抖音。')
    return mod


def pick_account(platform, name):
    rows, why = grant.accounts(platform.NAME)
    if not rows:
        raise Bad(f'{why}发布前要用户在偏好文件夹里放一份 {grant.ACCOUNTS}，写明每个账号的登录资料放在哪，写法见这个插件的 README。')
    if not name:
        if len(rows) > 1:
            raise Bad(f'{platform.LABEL}有好几个账号（{"、".join(rows)}），要用 --account 写明发哪一个，免得发错号。')
        name = next(iter(rows))
    if name not in rows:
        raise Bad(f'{platform.LABEL}账号里没有「{name}」。有：{"、".join(rows)}。')
    cfg = rows[name]
    nickname = str(cfg.get('页面上的账号名') or '').strip()
    same = [row for row in rows.values() if nickname and str(row.get('页面上的账号名') or '').strip() == nickname]
    if len(same) > 1:
        uid = str(cfg.get('账号编号') or '').strip()
        if not uid or sum(str(row.get('账号编号') or '').strip() == uid for row in same) != 1:
            raise Bad('这个平台有同名账号，请在发布账号设置里给要用的账号填写唯一的账号编号。')
    return name, cfg


def scratch_of(work, ctx):
    return work / (ctx.get('scratch') or '.creator/scratch') / 'publish'


def sheet_dir(work):
    """项目里放发布单的 发布/：是指到别处的链接或目录联接、真实位置跑出项目时不读不写（同类）。"""
    folder = work / FOLDER
    if os.path.lexists(folder):
        info = os.lstat(folder)
        root = Path(os.path.abspath(work)).resolve()
        if stat.S_ISLNK(info.st_mode) or getattr(info, 'st_reparse_tag', 0) == 0xA0000003 or root not in folder.resolve().parents:
            raise Bad(f'项目里的 {FOLDER} 是链接或目录联接，指到了别处，不读也不写。请用户把它换成普通文件夹。')
    return folder


def seal_of(sheet):
    body = {k: sheet[k] for k in ('platform', 'account', 'video', 'title', 'desc', 'topics', 'collection', 'cover_h', 'cover_v', 'ai', 'at', 'facts', 'files')}
    if 'target' in sheet:
        body['target'] = sheet['target']
    return hashlib.sha256(json.dumps(body, ensure_ascii=False, sort_keys=True).encode('utf-8')).hexdigest()


def stamp(path):
    with Path(path).open('rb') as stream:
        st = os.fstat(stream.fileno())
        digest = hashlib.file_digest(stream, 'sha256').hexdigest()
    return [st.st_size, st.st_mtime_ns, digest]


class Upload(dict):
    # 网页每次要文件时才交出只读副本，原片换了也要重新确认。
    def __init__(self, root, work, sheet):
        super().__init__()
        self.work, self.sheet = work, sheet
        for key in ('video','cover_h','cover_v'):
            src = inside(work, sheet[key], key)
            dest = Path(root) / key / src.name
            dest.parent.mkdir()
            shutil.copyfile(src, dest)
            dest.chmod(stat.S_IREAD)
            self[key] = str(dest)

    def verify(self, only=None):
        for key, dest in self.items():
            if only and key != only:
                continue
            rel = self.sheet[key]
            expected = self.sheet['files'][rel]
            if stamp(inside(self.work, rel, key)) != expected or stamp(dest)[-1] != expected[-1]:
                raise Bad(f'{rel} 和发布单不一样了，请重新准备并确认。')

    def __getitem__(self, key):
        self.verify(key)
        return super().__getitem__(key)


def save(work, sheet, create=False):
    folder = sheet_dir(work)
    folder.mkdir(parents=True, exist_ok=True)
    out = folder / f'{sheet["id"]}.json'
    tmp = folder / f'.{sheet["id"]}.{secrets.token_hex(12)}.tmp'
    try:
        with tmp.open('xb') as f:
            f.write(json.dumps(sheet, ensure_ascii=False, indent=2).encode('utf-8'))
        if create:
            if os.name == 'nt':
                os.rename(tmp, out)  # Windows 上目的名已存在时失败
            else:
                os.link(tmp, out)
        else:
            os.replace(tmp, out)
    finally:
        tmp.unlink(missing_ok=True)


def keep(work, sheet):
    """项目里的发布单副本写一份。写不进去（文件只读、被别的程序占着）不拦：真正算数的是用户文件夹里的台账。回有没有写成。"""
    try:
        save(work, sheet)
        return True
    except OSError:
        return False


def load(work, raw, strict=False):
    """发布单可以写编号，也可以写项目里的相对路径。读出来要封印对得上，不对就是被改过；封印还要和用户文件夹里台账记的那一份一样
    （项目里的 AI 能照算法重算封印，改不到用户文件夹）。strict（发之前）时台账里没有这一份也不行。"""
    name = raw.replace('\\', '/').split('/')[-1]
    path = sheet_dir(work) / (name if name.endswith('.json') else name + '.json')
    if not path.is_file():
        raise Bad(f'找不到发布单 {raw}。先用 publish 准备 做一份，或者看项目里「{FOLDER}」文件夹里有哪些。')
    try:
        sheet = json.loads(path.read_text(encoding='utf-8'))
        ok = seal_of(sheet) == sheet['seal'] and sheet.get('id') == path.stem
    except (OSError, ValueError, KeyError, TypeError, RecursionError):   # 套几千层的也是读不出来
        ok = False
    if not ok:
        raise Bad(f'发布单 {path.name} 读不出来，或者被改动过（里面有一道封印，对不上）。发布单不能手改，重新用 publish 准备 做一份。')
    kept = ledger.read(work, sheet['id'])
    if kept is not None and kept.get('seal') != sheet['seal']:
        raise Bad(f'发布单 {path.name} 和用户文件夹里记下的那一份对不上，被改动过。发布单不能手改，重新用 publish 准备 做一份。')
    if kept is not None and kept.get('cleared_at') and kept.get('state') == 'prepared' and sheet.get('state') in LIVE_STATES:
        sheet['state'] = 'prepared'   # 用户去平台看过没发出去，台账已经改回还没发，副本跟着改
        sheet.pop('sent_at', None)
    if kept is None and strict:
        raise Bad(f'用户自己的文件夹里没有发布单 {path.name} 的记录（不是这个软件的 publish 准备 做出来的，或者是更早以前做的）。重新用 publish 准备 做一份。')
    return sheet


def listing(sheet):
    topics = ' '.join('#' + t for t in sheet['topics']) or '（没有话题）'
    when = f'定时 {sheet["at"]}（北京时间）' if sheet['at'] else '立即发布'
    return '\n'.join([
        f'平台：{PLATFORMS[sheet["platform"]].LABEL}，账号：{sheet["account"]}',
        f'成片：{sheet["video"]}（{sheet["facts"]["video"]["seconds"]:.1f} 秒，{sheet["facts"]["video"]["width"]}x{sheet["facts"]["video"]["height"]}，'
        f'{sheet["facts"]["video"]["size"] / 2 ** 20:.1f} MB）',
        f'标题：{sheet["title"]}',
        f'简介：{sheet["desc"] or "（空）"}',
        f'话题：{topics}',
        f'合集：{sheet["collection"] or "（不放合集）"}',
        f'横封面：{sheet["cover_h"]}（{"x".join(map(str, sheet["facts"]["cover_h"]))}）',
        f'竖封面：{sheet["cover_v"]}（{"x".join(map(str, sheet["facts"]["cover_v"]))}）',
        f'内容由 AI 生成声明：{"勾选" if sheet["ai"] else "不勾"}',
        f'时间：{when}'])


def expiry_note(mod, cfg, account, scratch):
    state = mod.login_state(cfg, scratch)
    if state['state'] == 'ok' and state['days'] < mod.SOON:
        return f'提醒：{mod.LABEL}账号「{account}」的登录大约还剩 {state["days"]} 天到期，请用户趁早重新扫码登录一次。'
    return ''


# ---------- 命令 ----------

def prepare(a, work, ctx):
    mod = platform_of(a.platform)
    account, cfg = pick_account(mod, a.account)
    getattr(mod, 'check_account', lambda _cfg: None)(cfg)   # 这个平台还要账号设置里有什么（B 站要「分区」）
    video = inside(work, a.video, '成片')
    cover_h, cover_v = inside(work, a.cover_h, '横封面'), inside(work, a.cover_v, '竖封面')
    topics = [t.strip().lstrip('#') for t in re.split(r'[,，、\s]+', a.topics) if t.strip()]
    title = a.title.strip()   # 首尾的空格平台会削掉，页面上读回来的标题和发布单对不上，传完视频才停下；这里先削
    initial = {p: stamp(p) for p in (video, cover_h, cover_v)}
    errors = checks.check_text(title, a.desc, topics, mod.LIMITS)
    facts_v, bad, notes = checks.check_video(video, mod.LIMITS)
    errors += bad
    size_h, bad = checks.check_cover(cover_h, '横', mod.LIMITS)
    errors += bad
    size_v, bad = checks.check_cover(cover_v, '竖', mod.LIMITS)
    errors += bad
    errors += checks.check_schedule(a.at, mod.LIMITS)
    if len(topics) > 5:
        notes.append(f'话题有 {len(topics)} 个，平台通常只认前 5 个左右，多的可能不生效。')
    if errors:
        return '没有做发布单，本机检查没过：\n' + '\n'.join(f'- {e}' for e in errors) + '\n改好以后重发同一条 准备 命令。', 1
    rel = lambda p: p.relative_to(work.resolve()).as_posix()
    if any(stamp(p) != old for p, old in initial.items()):
        return '检查期间文件变了，请重新准备发布单。', 1
    stamp_id = checks.now().strftime('%Y%m%d-%H%M%S')
    sid = f'{stamp_id}-{mod.NAME}-{secrets.token_hex(10)}'
    sheet = dict(id=sid, target=confirm.target(cfg), platform=mod.NAME, account=account, video=rel(video), title=title, desc=a.desc, topics=topics, collection=a.collection,
                 cover_h=rel(cover_h), cover_v=rel(cover_v), ai=a.ai == 'yes', at=a.at,
                 facts=dict(video=facts_v, cover_h=list(size_h), cover_v=list(size_v)),
                 files={rel(p): old for p, old in initial.items()}, created=checks.now().strftime('%Y-%m-%d %H:%M'), state='prepared')
    sheet['seal'] = seal_of(sheet)
    if not ledger.write(work, dict(id=sid, seal=sheet['seal'], prepared_at=time.time(), video_hash=initial[video][-1], title=title, project=work.name,
                                   platform=mod.NAME, account=account, state='prepared', created=sheet['created']), create=True):
        return '没有做发布单：软件写不进用户自己的文件夹，记不下这份发布单的封印，做了也发不出去。请用户检查软件的用户文件夹。', 1
    save(work, sheet, create=True)
    if load(work, sid, strict=True)['seal'] != sheet['seal']:
        raise Bad('发布单没能核对，请重新准备。')
    ok = grant.grant(mod.ALIASES, account)
    lines = ['发布单做好了，本机检查全过（时长、大小、画面比例、标题字数、封面尺寸和比例、定时时间都核对过）。要发的内容原样如下：', listing(sheet)]
    if notes:
        lines += ['提示（不拦，但请留意）：'] + [f'- {n}' for n in notes]
    lines.append(f'发布单在 {FOLDER}/{sid}.json，不要手改，改了封印对不上就不能发。这一步没联网、没发任何东西。')
    lines.append('用户预先同意：已经写明允许，发的时候不用再问。' if ok['ok'] else
                 f'用户预先同意：还没有。{ok["why"]}所以 发 会停下来等用户；要么请用户把这一家写进「不用问.md」，要么用 ask owner 问用户（这次问不了用户就先不发）。')
    lines.append(f'下一步：publish 发 {sid} --confirm-publish（会交给后台做，上传视频要几分钟）。想先看页面能不能填满而不点发布，加 --dry。')
    if ctx.get('emit'):
        ctx['emit']('prepared', sheet=sid, platform=mod.NAME)
    notes = [confirm.NameOnly(work, mod, cfg).line(), expiry_note(mod, cfg, account, scratch_of(work, ctx))]
    return '\n'.join(lines + [n for n in notes if n]), 0


def today_count(work, sheet):
    """今天这个账号已经发了几条：数项目里的发布单，也数用户文件夹里的台账（删掉或改写项目里的发布单抹不掉台账）。"""
    day = checks.now().strftime('%Y-%m-%d')
    rows, kept_rows = {}, ledger.entries(work)
    for path in sheet_dir(work).glob('*.json'):
        if kept_rows.get(path.stem, {}).get('cleared_at') and kept_rows[path.stem].get('state') == 'prepared':
            continue
        try:
            other = json.loads(path.read_text(encoding='utf-8'))
            rows.setdefault(path.stem, []).append(dict(other, time=other.get('result', {}).get('time', other.get('sent_at', ''))))
        except (OSError, ValueError, AttributeError):
            continue
    for sid, kept in kept_rows.items():
        rows.setdefault(sid, []).append(dict(kept, time=kept.get('time') or kept.get('sent_at', '')))
    return sum(1 for got in rows.values() if any((r.get('platform'), r.get('account')) == (sheet['platform'], sheet['account']) and r.get('state') in LIVE_STATES
                                                   and str(r.get('time', ''))[:10] == day for r in got))


def about(one, sheet):
    """说清是哪条片、哪个项目、哪张单。"""
    place = f'项目「{one["project"]}」' if one['project'] else '另一个项目'
    if one['broken']:
        return f'{place}的发布记录「{one["sid"]}」坏了，看不出那次发出去没有'
    film = f'《{one["title"]}》' if one['title'] else '一条看不出片名的片'
    when = datetime.fromtimestamp(one['since'], checks.BJ).strftime('%m-%d %H:%M')
    return f'{film}在{place}里点过一次发布（{when}，北京时间，发布单 {one["sid"]}），结果还没查清'


def ask_look(work, sheet, mod, one=None):
    question = said.gone(one and one['title'] or sheet['title'], sheet, mod)   # 问点发布那时用的片名
    again = one and veto.last(work, question, one['since'], whoever=True)[0]
    return f'请用户去{mod.LABEL}的作品管理里看一眼。' + veto.how(question, '没有', again, f'然后运行 publish 没发 {sheet["id"]}，就能再发。已经在了就不用再发。')


def check_previous(work, sheet, cfg, mod):
    """这条片在这个账号上点过发布的，回结果还没查清的那几条。"""
    try:
        found = ledger.earlier(work, sheet, cfg)
    except OSError:
        raise Wait('没有发：用户文件夹里的发布记录这会儿读不了，没法核对这条片发过没有。等一会儿重新运行同一条命令。')
    for one in found:
        if one['sent']:
            raise Bad(f'没有发：做好这张发布单以后，《{one["title"]}》已经用发布单 {one["sid"]} 发到这个账号了，旧的这张不能再发。真要再发一条，重新用 publish 准备 做一份。')
    return [one for one in found if not one['cleared'] or veto.last(work, said.gone(one['title'] or sheet['title'], sheet, mod), one['cleared'])[0] is False]


def stop_unless_clear(work, sheet, cfg, mod):
    if found := check_previous(work, sheet, cfg, mod):
        one = found[0]
        first = f'可以先运行 publish 状态 {one["sid"]} --live 查一次。' if one['mine'] and not one['broken'] and one['sid'] != sheet['id'] else ''
        raise Wait(f'没有发，等用户确认：{about(one, sheet)}，再发可能会重复公开。\n{first}{ask_look(work, sheet, mod, one)}')


def not_sent(a, work, ctx):
    """用户自己去平台看过，这条片没发出去：把查不清的记录解开。只认用户在对话里亲口说的，不发任何东西。"""
    sheet = load(work, a.sheet, strict=True)
    mod = platform_of(sheet['platform'])
    account, cfg = pick_account(mod, sheet['account'])
    with ledger.account_lock(work, sheet['platform'], account) as locked:
        if not locked:
            return '没有改：同一个账号正在发别的片，或者用户文件夹写不进去。等一会儿重新运行同一条命令。', 1
        now, found = time.time(), check_previous(work, sheet, cfg, mod)
        if not found:
            return f'《{sheet["title"]}》没有查不清的发布记录，不用解开。', 0
        for one in found:
            if ledger.busy(one):
                return f'没有改：{about(one, sheet)}，还有任务正在等平台的回话。等它做完再运行同一条命令；要是那个任务已经意外中断，一小时后这个占用会自己解开。', 1
            if not veto.last(work, said.gone(one['title'] or sheet['title'], sheet, mod), one['since'])[0]:
                return f'没有改，等用户确认：{about(one, sheet)}。\n{ask_look(work, sheet, mod, one)}', EXIT_WAIT
        if not ledger.clear(work, sheet, found, now):
            return '没有改：用户文件夹里的发布记录写不进去。请用户查一下那个文件夹是不是只读，或被别的程序占着。', 1
    for one in found:
        if one['mine'] and one['same']:
            try:
                keep(work, load(work, one['sid']))
            except Bad:
                pass   # 项目里的副本没了也不要紧，算数的是台账
    return f'记下了：用户看过，《{sheet["title"]}》没有发出去。现在可以再发：publish 发 {sheet["id"]} --confirm-publish', 0


def question(a, work, ctx):
    """成员带着这张单的记号去问用户时，台子来要卡上的字和按钮。发过的、正在发的没有卡。"""
    sheet = load(work, a.sheet, strict=True)
    if (ledger.read(work, sheet['id']) or {}).get('state') in LIVE_STATES:
        raise Bad(f'发布单 {sheet["id"]} 已经发过或正在发，不用再问。')
    return json.dumps(dict(text=veto.card(sheet, platform_of(sheet['platform'])), choices=veto.CHOICES, confirm=True), ensure_ascii=False), 0


def send(a, work, ctx):
    sheet = load(work, a.sheet, strict=True)
    mod = platform_of(sheet['platform'])
    path = f'{FOLDER}/{sheet["id"]}.json'
    kept_state = (ledger.read(work, sheet['id']) or {}).get('state')
    if sheet['state'] in LIVE_STATES or kept_state in LIVE_STATES:
        now = kept_state if kept_state in LIVE_STATES else sheet['state']
        return (f'没有发：发布单 {sheet["id"]} 的状态是「{now}」，已经发过或正在发。重发会重复公开，先用 publish 状态 {sheet["id"]} --live 看现在的情况。'
                + (f'在平台上查不到的话，{ask_look(work, sheet, mod)}' if now in ('sending', 'sent_unconfirmed') else ''), 1)
    real = {}
    for what, rel in (('成片', sheet['video']), ('横封面', sheet['cover_h']), ('竖封面', sheet['cover_v'])):
        try:
            p = real[what] = inside(work, rel, what)   # looked at again now: a link put in its place since is followed and refused when it leads out of the project
        except Bad as error:
            return f'没有发：{error}', 1
        if rel not in sheet['files'] or stamp(p) != sheet['files'][rel]:
            return (f'没有发：{rel} 和做发布单时不一样了（改过或没了），本机检查已经不算数。请重新 publish 准备。', 1)
    problems = checks.check_schedule(sheet['at'], mod.LIMITS)
    if problems:
        return '没有发：' + problems[0] + '请重新 publish 准备（改定时的时间）。', 1
    account, cfg = pick_account(mod, sheet['account'])
    if sheet.get('target') != confirm.target(cfg):
        return '账号设置变了或发布单缺少账号信息，请重新准备并确认。', 1
    ok = grant.grant(mod.ALIASES, account)
    if not ok['ok']:
        return (f'没有发，等用户确认：{ok["why"]}\n发布是对外公开的动作，要用户事先写明才能不问。请用户在偏好文件夹的「不用问.md」里加一行，'
                f'例如「可以直接发布到{mod.LABEL}「{account}」，每天最多 2 条」；或者用 ask owner 问用户这一条。这次问不了用户就先不发，在回话里写明要用户定什么。\n'
                f'要发的内容在 {path}，用户可以先看：\n{listing(sheet)}'), EXIT_WAIT
    talk = veto.Talk(work, sheet, mod)
    talk.check(ctx.get('heard'))
    stop_unless_clear(work, sheet, cfg, mod)
    if ok['per_day'] is not None and today_count(work, sheet) >= ok['per_day']:
        return (f'没有发，等用户确认：「{ok["file"]}」里写的上限是每天 {ok["per_day"]} 条，今天这个账号已经发了 {today_count(work, sheet)} 条（只数这个项目里发布单记下的）。'
                f'要多发请用户改上限或亲口同意。发布单在 {path}。'), EXIT_WAIT
    if not a.confirm_publish and not a.dry:
        checked = confirm.NameOnly(work, mod, cfg).line()
        return (f'预览，还没发。会发的内容：\n{listing(sheet)}\n' + (checked + '\n' if checked else '') + f'用户预先同意：{ok["line"]}\n'
                '确认无误后，原命令加上 --confirm-publish 才会真发（只想看页面能不能填满、不点发布，加 --dry）。'), 1
    scratch = scratch_of(work, ctx)
    state = mod.login_state(cfg, scratch)
    if state['state'] in ('missing', 'expired'):
        return f'没有发，等用户确认：{mod.LABEL}账号「{account}」没有登录（{state["why"]}）。{mod.login_howto(cfg)}', EXIT_WAIT
    if not cfg.get('页面上的账号名'):
        return (f'没有发：{grant.ACCOUNTS} 里账号「{account}」没写「页面上的账号名」。发之前要核对页面上登录的真是这个号，免得发错号。'
                '请用户补上（写创作者中心里显示的昵称）。'), 1
    if not a.now:
        what = '预检（只填表，不点发布）' if a.dry else '真发'
        return (f'前面的闸都过了：发布单没被改、文件没变、时间在允许范围里、用户预先同意了（{ok["line"]}）、登录没到期。{what}要传整条视频，不止两分钟，交给后台做：\n'
                f'later @publish 发 {sheet["id"]}' + (' --dry' if a.dry else ' --confirm-publish') + '\n做完软件会把结果发给你；中途卡在哪一步，回话里会写，截图在项目的草稿区。'), 0
    with ledger.sending(work, sheet['id']) as free:   # 同一张发布单同一时刻只许一个任务在发：两个任务各自读到「还没发」就会各发一条
        if not free:
            return (f'没有发：发布单 {sheet["id"]} 现在有另一个任务正在发（或预检）。等它做完，用 publish 状态 {sheet["id"]} --live 看结果，不要同时再发一遍。'
                    '要是确认没有任务在发，一小时后这个占用会自己解开。'), 1
        kept_state = (ledger.read(work, sheet['id']) or {}).get('state')   # 等到轮到自己了再看一遍：前一个任务可能刚刚发完
        if kept_state in LIVE_STATES:
            return (f'没有发：发布单 {sheet["id"]} 的状态刚刚变成「{kept_state}」，已经发过或正在发。先用 publish 状态 {sheet["id"]} --live 看现在的情况。', 1)
        if not scratch.resolve().is_relative_to(work.resolve()):
            raise Bad('发布暂存目录不在项目里，已停止上传。')
        scratch.mkdir(parents=True, exist_ok=True)
        with tempfile.TemporaryDirectory(dir=scratch, prefix='upload-', ignore_cleanup_errors=True) as temp:
            copies = Upload(temp, work, sheet)
            return send_now(a, work, ctx, sheet, mod, cfg, account, scratch, copies, talk)


def send_now(a, work, ctx, sheet, mod, cfg, account, scratch, real, talk=None):
    files = real if isinstance(real, Upload) else dict(video=str(real['成片']), cover_h=str(real['横封面']), cover_v=str(real['竖封面']))
    shots = scratch / 'shots'

    def before_click():
        files.verify()
        if confirm.target(pick_account(mod, account)[1]) != sheet['target']:
            raise Bad('账号设置变了，请重新确认。')
        if load(work, sheet['id'], strict=True)['seal'] != sheet['seal']:
            raise Bad('发布单已经换了，请重新确认。')
        with ledger.account_lock(work, sheet['platform'], account) as locked:
            if not locked:
                raise Bad('没有点投稿：同账号正在核对当日额度，或用户文件夹写不进去。发布按钮没点过，什么都没发出去。')
            kept_now = (ledger.read(work, sheet['id']) or {}).get('state')
            if kept_now in LIVE_STATES:
                raise Bad(f'没有点投稿：发布单 {sheet["id"]} 的状态已经是「{kept_now}」，不会重发。发布按钮没点过，什么都没发出去。')
            stop_unless_clear(work, sheet, cfg, mod)
            ok_now = grant.grant(mod.ALIASES, account)
            if not ok_now['ok']:
                raise Wait(f'没有发，等用户确认：{ok_now["why"]}发布按钮没点过，什么都没发出去。')
            if ok_now['per_day'] is not None:
                used = today_count(work, sheet)
                if used >= ok_now['per_day']:
                    raise Wait(f'没有发，等用户确认：文件「{ok_now["file"]}」里写的上限是每天 {ok_now["per_day"]} 条，今天这个账号已经发了 {used} 条（只数这个项目里发布单记下的）。'
                               f'要多发请用户改上限或亲口同意。发布按钮没点过，什么都没发出去。')
            talk.check(ctx.get('heard'))
            sent_at = checks.now().strftime('%Y-%m-%d %H:%M:%S')
            was = ledger.read(work, sheet['id'])
            # first in the user's folder: what the day's count and the resend check go by. 记不下就不点：点了以后没有「正在发」的记录，防重复和每天几条的数都靠不住
            if not ledger.mark(work, sheet['id'], state='sending', user_hash=ledger.identity(cfg),
                               video_hash=sheet['files'][sheet['video']][-1], sent_at=sent_at, sent_t=time.time(), time=sent_at, **talk.book(was or {})):
                raise Bad('没有点投稿：用户文件夹里的发布台账写不进去，记不下「正在发」，点了以后就没法防重复发。请用户查一下软件的用户文件夹（是不是只读，或被别的程序占着）。发布按钮没点过，什么都没发出去。')
            sheet['state'], sheet['sent_at'] = 'sending', sent_at
            keep(work, sheet)

        def cancel():
            # 只在调用按钮前的检查失败时撤销占位。已经交给网页的点击绝不解锁。
            sheet['state'] = 'prepared'
            sheet.pop('sent_at', None)
            now = ledger.read(work, sheet['id']) or {}   # 最后这一下听见用户叫停，刚记下的 held 别盖掉
            if not ledger.write(work, dict(was, held=now.get('held') or was.get('held'))) or not keep(work, sheet):
                raise Bad('还没点发布，但没能更新发布记录。请先检查磁盘。')

        def last():
            talk.check(ctx.get('heard'))
            talk.spend()

        return confirm.Reservation(last, cancel)

    names = confirm.NameOnly(work, mod, cfg, ask=not a.dry)
    try:
        result = mod.publish({**cfg, confirm.NAME_ONLY: names}, sheet, files, shots, send=not a.dry, before_click=before_click)
        if a.dry:
            files.verify()
    except mod.Stop as stop:
        sheet['last_stop'] = dict(step=stop.step, why=stop.why, shot=stop.shot, time=checks.now().strftime('%Y-%m-%d %H:%M:%S'))
        keep(work, sheet)
        where = f'截图在 {(shots / stop.shot).relative_to(work).as_posix()}。' if stop.shot else '没截到图。'
        sent = '注意：发布按钮已经点过，发没发出去不确定，不要重发，先用 publish 状态 --live 查。' if sheet['state'] == 'sending' else '发布按钮没点过，什么都没发出去。'
        if getattr(stop, 'handed', False):
            sent = '小薇没有点发布。页面已交给你操作，结果请先到平台核对，不要重复发布。'
        return f'停在「{stop.step}」这一步：{stop.why}\n{where}{sent}', 1
    except Bad:
        raise
    except Exception as error:   # 页面关了、浏览器崩了这类没想到的错：不抛调用栈，说清按钮点没点过
        sent = '注意：发布按钮已经点过，发没发出去不确定，不要重发，先用 publish 状态 --live 查。' if sheet['state'] == 'sending' else '发布按钮没点过，什么都没发出去。'
        return f'没做完：页面操作出了没想到的错（{type(error).__name__}）。{sent}', 1
    if a.dry:
        return (f'预检做完：{result["text"]}{names.line()}截图 {(shots / result["shot"]).relative_to(work).as_posix()}。真发时再用 --confirm-publish。'), 0
    sheet['state'] = {'scheduled': 'scheduled', 'unknown': 'sent_unconfirmed', 'not_found': 'sent_unconfirmed'}.get(result['state'], 'sent')
    sheet['result'] = dict(state=result['state'], text=result['text'], shot=result['shot'], time=checks.now().strftime('%Y-%m-%d %H:%M:%S'))
    ledger.mark(work, sheet['id'], state=sheet['state'], time=sheet['result']['time'])
    saved = keep(work, sheet)
    if ctx.get('emit'):
        ctx['emit']('published', sheet=sheet['id'], platform=sheet['platform'], state=result['state'])
    word = '定时已设好' if result['state'] == 'scheduled' else '已点发布'
    if sheet['state'] == 'sent_unconfirmed':
        word = '已点发布，结果尚未确认，请先查状态，不要重发'
    elif sheet['at'] and result['state'] == 'published':
        word = '平台显示已发布'
    elif result['state'] == 'rejected':
        word = '没通过审核'
    return (('' if saved else f'（项目里 {FOLDER}/{sheet["id"]}.json 这份副本没写成：文件是只读的，或被别的程序占着。用户文件夹里的台账已经记上，不会重发。）\n')
            + f'{word}：{sheet["title"]}（{mod.LABEL}「{account}」）。作品管理页上看到的状态：{LOOK.get(result["state"], result["state"])}。'
            f'{names.line()}页面原文摘要：{result["text"]}\n截图 {(shots / result["shot"]).relative_to(work).as_posix()}。过审要等平台，之后用 publish 状态 {sheet["id"]} --live 再查。'
            '回话里请写明发到了哪个账号、什么时间。'), 0


def status(a, work, ctx):
    lines = []
    scratch = scratch_of(work, ctx)
    if not a.sheet:
        names = [a.platform] if a.platform else [n for n, m in PLATFORMS.items() if getattr(m, 'READY', True)]
        for name in names:
            mod = platform_of(name)
            rows, why = grant.accounts(name)
            if not rows:
                lines.append(f'{mod.LABEL}：{why}')
            for account, cfg in rows.items():
                lines.append(f'{mod.LABEL}账号「{account}」：{describe_login(mod, cfg, scratch)}')
                if a.live:
                    lines.append('  页面上看：' + live_login(mod, cfg, scratch))
        return '\n'.join(lines) or '没有账号可查。', 0
    sheet = load(work, a.sheet)
    mod = platform_of(sheet['platform'])
    account, cfg = pick_account(mod, sheet['account'])
    lines.append(f'发布单 {sheet["id"]}：{sheet["title"]}（{mod.LABEL}「{account}」），本机记的状态：{sheet["state"]}')
    if sheet.get('result'):
        r = sheet['result']
        lines.append(f'发出时的记录（{r["time"]}）：{LOOK.get(r["state"], r["state"])}。')
    if sheet.get('last_stop'):
        s = sheet['last_stop']
        lines.append(f'最近一次停下（{s["time"]}）：在「{s["step"]}」，{s["why"]}')
    lines.append(f'登录：{describe_login(mod, cfg, scratch)}')
    if a.live:
        try:
            got = mod.sheet_status(cfg, sheet, scratch / 'shots')
        except Bad as error:
            return '\n'.join(lines + [str(error)]), 1
        if got['state'] == 'blocked':
            lines.append(f'页面上没查成，停在「{got["step"]}」：{got["why"]}')
            return '\n'.join(lines), 1
        lines.append(f'作品管理页上：{LOOK.get(got["state"], got["state"])}' + (f'。原文：{got["text"]}' if got.get('text') else '。'))
        if got['state'] in ('rejected', 'reviewing', 'scheduled', 'published') and sheet['state'] in ('sending', 'sent_unconfirmed'):
            sheet['state'] = 'scheduled' if got['state'] == 'scheduled' else 'sent'
            sheet['result'] = dict(state=got['state'], text=got['text'], shot='', time=checks.now().strftime('%Y-%m-%d %H:%M:%S'))
            ledger.mark(work, sheet['id'], state=sheet['state'], sent_t=time.time())   # 这时才知道发出去了：在这以前做好的别的发布单不能再发
            keep(work, sheet)
            lines.append('已把发布单的状态更新成查到的结果。')
        elif got['state'] == 'not_found' and sheet['state'] in ('sending', 'sent_unconfirmed'):
            lines.append('不能只凭这次没找到就当成没发出去。' + ask_look(work, sheet, mod))
    else:
        lines.append('这是本机记的状态，没联网。要看平台上现在怎样，加 --live。')
    return '\n'.join(lines), 0


def describe_login(mod, cfg, scratch):
    s = mod.login_state(cfg, scratch)
    if s['state'] == 'ok':
        soon = f'，快到期了，请用户趁早重新扫码登录' if s['days'] < mod.SOON else ''
        return f'登录还在，大约还剩 {s["days"]} 天到期{soon}。'
    if s['state'] == 'unknown':
        return f'看不出（{s["why"]}）。'
    return f'没登录或已过期（{s["why"]}）{mod.login_howto(cfg)}'


def live_login(mod, cfg, scratch):
    try:
        got = mod.check_login_live(cfg, scratch / 'shots')
    except Bad as error:
        return str(error)
    return '登录有效，账号对得上。' if got['ok'] else f'停在「{got["step"]}」：{got["why"]}'


def run(args, ctx):
    if args and args[0] in ('help', '--help', '-h'):
        return USAGE, 0
    if not args or args[0] not in ('准备', '发', '状态', '没发', 'question'):
        return USAGE, 1
    work = Path(ctx['work'])
    veto.hold(ctx.get('spend_key'))
    try:
        a = parser().parse_args(args)
        if a.cmd == '准备':
            return prepare(a, work, ctx)
        if a.cmd == '发':
            return send(a, work, ctx)
        if a.cmd == '没发':
            return not_sent(a, work, ctx)
        if a.cmd == 'question':
            return question(a, work, ctx)
        return status(a, work, ctx)
    except Wait as error:
        return str(error), EXIT_WAIT
    except Bad as error:
        return str(error), 1
    except OSError as error:   # 文件只读、被占着、磁盘满了：没想到的读写错，不抛调用栈、不带本机路径
        return (f'没做成：读写文件出了问题（{type(error).__name__}，多半是文件只读或被别的程序占着）。'
                '要是在发布的过程中，先用 publish 状态 --live 看一眼发出去没有，不要直接重发。'), 1


def later_main(argv):
    """later.py 用：工作目录 发 单号 --confirm-publish [--dry]。后台里直接做，不再交回 later；闸照样过。"""
    if len(argv) < 3 or argv[1] != '发':
        print('用法：later.py 工作目录 发 发布单 --confirm-publish [--dry]')
        return 1
    text, code = run(list(argv[1:]) + ['--now'], dict(work=argv[0], spend_key=os.environ.pop(veto.HELD_ENV, None)))   # 钥匙一启动就从环境里拿掉
    print(text)
    return code
