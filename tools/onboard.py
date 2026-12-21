"""The core half of the first-run guide: which vendors to offer, which AI program each runs on here, keeping and testing a key, and
the team new projects get from what the user connected. The window's half (finding programs, downloading them, the pages) calls
this.

    python -B -m tools.onboard   with one line of JSON on stdin: {"op": ..., "payload": {...}}
    answers one line: {"ok": true, "value": ...} or {"ok": false, "error": "<one sentence for the user>"}

Ops: offers, pick, has-key, save-key, check, apply, own-key, allow-own, probe, try-free (one free OpenCode model asked one sentence),
harnesses, custom-routes, save-custom (the new window's first row and its 「其他」). Which program a vendor runs on is decided in one place: presets/onboard.json.
A key is kept only in the Windows credential vault (the route store, the same one 订阅接入 uses) and handed to the program's process
for each turn (tools/key_routes.py); it is never written into the program's own settings, never printed and never sent back.
"""
import json
import sys
import tempfile
from pathlib import Path

from tools import key_check
from tools.routes_loader import PRESETS, read, require

KEYED = dict(claude='claude_route', opencode='opencode_key', dsh='dsh_key', kimi='kimi_key', mcode='mcode_key', codebuddy='codebuddy_key')
CHANNEL = dict(claude='claude_route')   # a program's name among a preset's channels, where it differs from its own
OWN = dict(claude='claude', codex='codex', agy='antigravity', gemini='gemini')   # programs the user is logged in to, run on their own login
SIGNED = dict(kimi='kimi', mcode='mcode')   # programs a plan can run on with their own login instead of a key
VIOLA, REVIEWER = 'Viola', '审片员'
SAY = {'no-program': '{title} 用的程序还没装好，装好以后再试一次。',
       'no-key': '还没有填 {title} 的 API Key。',
       'signed-out': '{program} 还没有登录。在它打开的网页里登录好，再回来点「我登录好了」。',
       'not-free': '这个模型不在 OpenCode 自带模型里，不能用这里直接试通。',
       'free-failed': 'OpenCode 自带的模型在这台电脑上没试通，暂时用不了。可以过一会儿再试，或接入其他 AI 服务。',
       'own-key': '{program} 里配的是你自己的 API Key，你还没同意使用，所以这一家没接上。回去同意一次就能接上。',
       'nothing': '选的这几家都还没接好，新项目先用软件自带的那一组成员。',
       'blind': '接好的这几家都看不了图片，{who}现在只能核对文字，看不了画面。想让它看画面，到设置里的「AI 服务」再接一家能看图的 AI。',
       # Key 对、账户没钱（key_check 的 no-balance）：Key 照样存下、能接上，告诉用户没钱和去哪充（套餐是没买或过期）
       'kept-no-balance': 'API Key 是对的，已存好，但{name}账户没余额。去官网充好值才能干活，不用再填 Key。',
       'kept-no-plan': 'API Key 是对的，已存好，但{name}账号没买套餐或已过期。去官网买好套餐才能干活，不用再填 Key。'}


def kept_no_balance(item, way):
    """A right key on an account with no money (or no plan): the key is kept and the user gets in, told where to top up.
    save_key and check say it the same way, so the same key is never 'saved' on one screen and 'failed' on the next."""
    name = item['title']
    name = (' ' if name[:1].isascii() else '') + name + (' ' if name[-1:].isascii() else '')   # a space only where English meets Chinese
    return dict(ok=True, code='no-balance', why=SAY['kept-no-plan' if way['kind'] == 'plan' else 'kept-no-balance'].format(name=name))


def table(root=PRESETS):
    data = read(root / 'onboard.json')
    require(isinstance(data, dict) and data.get('version') == 1 and isinstance(data.get('providers'), list))
    for item in data['providers']:
        require({'id', 'title', 'billing'} <= item.keys() and item['billing'])
        for way in item['billing']:
            require(way['kind'] in ('plan', 'metered') and isinstance(way['programs'], list) and isinstance(way['fallback'], list))
    return data['providers']


def entry(provider, billing):
    item = next((p for p in table() if p['id'] == provider), None)
    require(item is not None, '不认识这家服务商。')
    way = next((w for w in item['billing'] if w['kind'] == billing), None)
    require(way is not None, '这家没有这种付费方式。')
    return item, way


ROUTES = None   # a route store to use instead of the user's (tests)


def store():
    from shell.routes_store import RouteStore
    return ROUTES or RouteStore()


def offers():
    """What the guide lists, in its order: each vendor and how one pays it, with where to get the key."""
    presets = store().presets
    return [dict(id=p['id'], title=p['title'], login='key',
                 billing=[dict(kind=w['kind'], name=w['name'], key_page=presets[w['preset']]['key_page'], **({'login': w['login']} if w.get('login') else {}))
                          for w in p['billing']])
            for p in table()]


def pick(provider, billing, installed=(), failed=()):
    """The program this vendor runs on here: one of its own list already on this computer, else the one to download, else (that one
    failed to install) another this computer has. {program, download, fallback}: program None when there is none."""
    _, way = entry(provider, billing)
    have = lambda name: name in installed and name not in failed   # noqa: E731
    chosen = next((p for p in way['programs'] if have(p)), None)
    download = chosen is None and bool(way.get('download')) and way['download'] not in failed
    chosen = chosen or (way['download'] if download else next((p for p in way['fallback'] if have(p)), None))
    return dict(program=chosen, download=download, fallback=[p for p in way['programs'] + way['fallback'] if have(p) and p != chosen])


def why_download(provider, billing, installed=(), broken=()):
    """pick 要下载时，为什么不用这台电脑上已经有的程序：{code, program, have} 或 None
    （要下载的这一家用不着别的程序、电脑上也没有别的 AI 程序时）。code：broken（要的那个程序电脑上有但起不来）、own-first（电脑上有能退过去的程序，
    先用这家自己的程序）、terms（这家的条款只许名单里的程序，电脑上的那几个不在名单里，智谱套餐）、unsupported（电脑上的那几个讲不了这一家）。"""
    _, way = entry(provider, billing)
    usable = [p for p in installed if p not in broken]
    got = pick(provider, billing, usable)
    if not got['download']:
        return None
    want = way['download']
    if want in broken:
        return dict(code='broken', program=want, have=[want])
    if got['fallback']:
        return dict(code='own-first', program=want, have=got['fallback'])
    allowed = set(way['programs'] + way['fallback'])
    others = [p for p in usable if p not in allowed and p in RUNNERS]
    if others:
        return dict(code='terms' if way.get('only') == 'terms' else 'unsupported', program=want, have=others)
    return None


RUNNERS = ('kimi', 'mcode', 'dsh', 'opencode', 'codebuddy', 'claude')   # programs a vendor's key or plan can run on (presets/onboard.json)


def rows_of(routes, preset):
    """This vendor's rows on its own address; one the user moved to an address of theirs holds that address's key, not the vendor's."""
    return [r for r in routes.list() if r['preset_id'] == preset and routes.at_vendor(preset, r['harness'], r['endpoint'])]


def has_key(provider, billing):
    _, way = entry(provider, billing)
    return any(r['has_key'] for r in rows_of(store(), way['preset']))


def kept_key(routes, preset):
    """The key kept for this vendor and way of paying, read inside this process only (to give a new route of it the same key)."""
    row = next((r for r in rows_of(routes, preset) if r['has_key']), None)
    return routes.vault.read(routes._slot(row)) if row else None


def route(routes, preset, program, model, key):
    """The route of this vendor on this program and model, made (with the key) when it is not there yet: its seat's model name."""
    harness = CHANNEL.get(program, program)
    row = next((r for r in rows_of(routes, preset) if r['harness'] == harness and r['model'] == model), None)
    if row and row['has_key']:
        return row['selector']
    if row:
        return routes.set_key(row['id'], key, endpoint=row['endpoint'])['selector']
    data = dict(preset_id=preset, harness=harness, model=model, enabled=True, name=routes.presets[preset]['title'])
    return routes.save(data, key=key, approve_metered=routes.presets[preset]['billing'] == 'metered')['selector']


def home_key(key):
    """A separate subscription. Never rebind an old project's account or revive a disabled route."""
    from tools.key_helper import Vault
    from core.desk import project
    from core.gate import facts
    import os

    item, way = entry('deepseek', 'metered')
    try:
        key = Vault.clean(key)
    except ValueError:
        return dict(ok=False, code='bad-key')
    checked = key_check.check(way['preset'], key)
    if checked.get('code') == 'no-balance':
        checked = kept_no_balance(item, way)
    elif not checked['ok']:
        return checked

    routes = store()
    preset = routes.presets[way['preset']]
    data = dict(preset_id=way['preset'], harness='dsh', model=preset['models'][0]['id'],
                name=preset['title'], enabled=True)
    row = routes.save(data, key=key, approve_metered=True)
    try:
        selector = row['selector']
        routes.resolve('dsh', selector)
        if not row['program_ready']:
            raise ValueError(SAY['no-program'].format(title='DeepSeek Harness'))
        # A configured team belongs to the user. Only the next new project's Viola gets this selector.
        target = routes.folder / '默认项目.json'
        if target.exists():
            return dict(checked, next=selector)
        team = read(project.TEAM)
        for seat in [team['viola'], *team['team'].values()]:
            seat.update(base=KEYED['dsh'], model=selector)
        raw = (json.dumps(team, ensure_ascii=False, indent=1) + '\n').encode('utf-8')
        # Publish a complete file only if no other window set up a team in the meantime.
        with tempfile.NamedTemporaryFile(dir=target.parent, delete=False) as tmp:
            spare = Path(tmp.name)
        try:
            spare.write_bytes(raw)
            facts.wrote(target, raw)
            try:
                os.link(spare, target)
            except FileExistsError:
                return dict(checked, next=selector)
        finally:
            try:
                spare.unlink(missing_ok=True)
            except OSError:
                pass
        return checked
    except Exception:
        routes.remove(row['id'])
        raise


def save_key(provider, billing, key, unverified=False, program=None):
    """Test the key with the vendor and keep it when it works (or, when nothing could be asked and unverified is set, keep it to be
    tested later). {ok: True[, unverified: True]} or {ok: False, code, why}."""
    from tools.key_helper import Vault
    item, way = entry(provider, billing)
    try:
        key = Vault.clean(key)
    except ValueError as error:
        return dict(ok=False, code='bad-key', why=str(error))
    found = key_check.check(way['preset'], key)   # a vendor with no way to ask (CodeBuddy) is told at its first piece of work
    late = not found['ok'] and (found['code'] == 'unchecked' or found['code'] in ('offline', 'unreachable') and unverified)
    if found.get('code') == 'no-balance':   # a right key on an account with no money (or no plan): kept, so the user gets in and only tops up
        found = kept_no_balance(item, way)
    if not found['ok'] and not late:
        return found
    routes = store()
    preset = routes.presets[way['preset']]
    holder = program or (way['programs'] + [way['download']])[0]
    if CHANNEL.get(holder, holder) not in [c['harness'] for c in preset['channels']]:
        holder = next(c['harness'] for c in preset['channels'] if c['harness'] != 'claude_route')
    for row in rows_of(routes, way['preset']):   # a new key replaces the old one on every route of this vendor
        if row['has_key']:
            routes.set_key(row['id'], key, endpoint=row['endpoint'])
    try:
        route(routes, way['preset'], holder, preset['models'][0]['id'], key)
    except ValueError as error:
        return dict(ok=False, code='bad-key', why=str(error))
    return dict(ok=True, unverified=True) if late else found   # a right key whose plan is spent for now, or with no money, says so, kept all the same


def signed_in(program):
    """Is this program logged in to its own account, as far as can be seen without reading its token? Kimi Code keeps its login as a file
    named in its settings, and counts as logged in too when the user agreed to run on a key set up in its own settings (such a
    login was read as none and the guide asked the user to log in again); MiniMax Code says which account it uses in its provider list."""
    from core import bases
    if program == 'kimi':
        kimi = bases.get('kimi')
        return kimi.account() or bool(set(kimi.own_keys()) & set(kimi.runnable()))
    if program == 'mcode':
        return bases.get('mcode').signed_in()
    return False


def own_key(program):
    """A key the user set up in the program's own settings (Kimi Code), or the accounts and keys an AI program already set up by itself runs
    on (OpenCode, DeepSeek Harness: HARNESSES): {found: how many models run on one, model: the one the guide asks about, agreed: the user let
    the software use that one}. Nothing is read out of a key. {found: 0} otherwise."""
    from core import bases
    from core.bases.base import allowed
    if program in HARNESSES:
        mine = own_models(program)
        choice = own_choice(program, mine)
        return dict(found=len(mine), model=choice, agreed=bool(choice) and allowed(program, choice))
    if program != 'kimi':
        return dict(found=0, model=None, agreed=False)
    kimi = bases.get('kimi')
    mine, choice = kimi.own_keys(), kimi.own_choice()
    return dict(found=len(mine), model=choice, agreed=bool(choice) and choice in kimi.runnable())


# 电脑上已经装好、自己配好了账号或 Key 的 AI 程序（新界面「选 AI」最前面那一组）：程序编号就是核心底座的名字，也是允许的线路.json 里的那一栏。
# 用它自己配的账号或 Key 干活可能花用户的钱：和 Kimi Code 自带 Key 一样，用户点过头（allow_own 记进允许的线路.json）才配进团队（seats 再查一次）。
HARNESSES = ('opencode', 'dsh')
OPENCODE_OWN = 'opencode'   # OpenCode 自带的那一家（opencode/...）：没登录也列得出来（空用户目录也一样），不算用户自己配的


def own_models(program):
    """这个程序自己配好的模型（不起模型、不读 Key）。OpenCode：`opencode models` 列出的、不是它自带那一家的（用户 auth login 过或环境变量里有 Key 的）。
    DeepSeek Harness：无界面配置里的线路，且它要的 Key 变量在环境里、或者它自己放 Key 的文件在（只看在不在，不打开）。读不出来回 []。"""
    from core import bases
    try:
        if program == 'opencode':
            return [m['id'] for m in bases.get('opencode').models() or [] if m['id'].partition('/')[0] != OPENCODE_OWN]
        if program == 'dsh':
            dsh = bases.get('dsh')
            listed = [m['id'] for m in dsh.models() or []]
            return listed if listed and dsh_keyed(dsh) else []
    except Exception:   # noqa: BLE001  读不出来就当没配
        return []
    return []


def dsh_keyed(dsh):
    """dsh 的无界面配置写的是 Key 的变量名（apiKeyEnv）：变量在这个进程的环境里，或者 dsh 自己放 Key 的文件（它的主目录下 .env、.credentials.yaml）在。只看在不在。"""
    import os
    import re
    from core.bases.dsh import providers
    names = {m.group(1) for lines in providers(dsh.dump()[0]).values() for line in lines
             for m in [re.search(r"apiKeyEnv:\s*['\"]?([A-Za-z_][A-Za-z0-9_]*)", line)] if m}
    if any(os.environ.get(n) for n in names):
        return True
    home = dsh.home('DSH_HOME', '.dsh')
    return any((home / f).is_file() for f in ('.env', '.credentials.yaml'))


def own_choice(program, mine=None):
    """用户点头时问的那一个模型（一次点头只开一条，和 Kimi.own_choice 一样）：OpenCode 设置里的默认模型在里面就用它，不然第一个。"""
    from core import bases
    mine = own_models(program) if mine is None else mine
    if not mine:
        return None
    if program == 'opencode':
        try:
            oc = bases.get('opencode')   # 2.x 不带 --standalone 会起一个长驻的服务、各轮共用它的设置和 Key
            done = oc.ask(['debug', 'config', *oc.alone()]) or ('', 1)
            default = json.loads(done[0]).get('model') if done[1] == 0 else None
        except (ValueError, AttributeError, TypeError):
            default = None
        if default in mine:
            return default
    return mine[0]


def harnesses(only=None):
    """新界面最前面那一组：这台电脑上装好、自己配好了的 AI 程序，每个 {program, title, models: 几个, model: 点头问的那个, agreed}。没配好的不列。
    only：引导已经找到、起得来的那几个（只查它们，不再问一遍版本）；不给时照旧先问 usable()。每个程序的模型只列一次（原来列两遍）。"""
    from core import bases
    from core.bases.base import allowed
    out = []
    for program in HARNESSES:
        if only is not None and program not in only:
            continue
        try:
            if only is None and bases.get(program).usable()[0] is False:
                continue
        except Exception:   # noqa: BLE001
            continue
        mine = own_models(program)
        if not mine:
            continue
        choice = own_choice(program, mine)
        out.append(dict(program=program, title=HARNESS_TITLES[program], models=len(mine), model=choice, agreed=bool(choice) and allowed(program, choice)))
    return out


HARNESS_TITLES = dict(opencode='OpenCode', dsh='DeepSeek Harness')


def glob_safe(name):   # an alias as a pattern of 允许的线路.json that matches only itself (fnmatch: * ? [ are special)
    return ''.join(f'[{c}]' if c in '*?[' else c for c in name)


def allow_own(program, model=None):
    """The user agreed (in the guide) to run on the key set up in the program's own settings: that one alias (Kimi.own_choice, never every
    own-key alias at once) goes into 允许的线路.json, the same list the harness checks before each turn (core/bases/base.py allowed), next to
    what the user listed there before, matching only itself. {ok, models: 1, model}."""
    from core import bases
    from core.bases.base import ROUTES, Stop, user_dir, user_file
    require(program == 'kimi' or program in HARNESSES, '这个程序没有自己配的 API Key。')
    choice = bases.get('kimi').own_choice() if program == 'kimi' else own_choice(program)
    require(bool(choice), '这个程序没有自己配的 API Key。')
    require(model is None or model == choice, f"{dict(HARNESS_TITLES, kimi='Kimi Code').get(program, program)} 现在要用的模型不是刚才问你的那个了，再看一眼再同意。")   # 用户同意的是页面上写的那个
    try:
        listed = user_file(ROUTES, {})
    except Stop:   # the user wrote it by hand and it does not read: never overwrite what they wrote
        listed = None
    require(isinstance(listed, dict), '允许的线路.json 不是软件认得的写法，先把它改好或删掉再试。')
    have = listed.get(program) if isinstance(listed.get(program), list) else []
    listed[program] = have + ([glob_safe(choice)] if glob_safe(choice) not in have else [])
    folder = user_dir()
    folder.mkdir(parents=True, exist_ok=True)
    tmp, data = folder / f'{ROUTES}.tmp', json.dumps(listed, ensure_ascii=False, indent=1).encode('utf-8')
    try:   # only the user sets it (USER_ONLY): the window's receipt first, so a put-back at the end of a member's round leaves it
        from core.gate import facts
        facts.wrote(folder / ROUTES, data)
    except Exception:   # noqa: BLE001  no receipt only means it may be put back, never that it is not written
        pass
    tmp.write_bytes(data)
    tmp.replace(folder / ROUTES)
    return dict(ok=True, models=1, model=choice)


# 「当场试一下」：一个已装的程序现在能不能用、差哪一步，只用不花钱的办法看。
# state：ok（登录了，或存的 Key 用不花钱的办法问过是对的）、quota-unknown（Key 或它自己的设置都在，但额度只有干活时才知道，不花钱问不了）、
# signed-out（没登录）、own-key（Kimi Code 自带 Key 要用户点头）、no-key（程序本身不登录，要填一把 Key）、bad-key、used-up（额度用完）、
# blocked（登录的方式软件不用，比如 Claude Code 登的是按量 API Key）、offline、unreachable、unknown（查不出来）。
# ready：用户这时什么都不用再做（ok、quota-unknown）。fix：去做那一步的按钮 {kind: login|login-outside|own-key|key|retry, providers}。
FREE_CHECK = lambda preset: preset in key_check.CHECKS and preset not in key_check.COST   # noqa: E731  有不花钱的问法的预设
HARNESS = dict(claude='claude', codex='codex', agy='antigravity', gemini='gemini')
# 能用自己的账号登录、可登没登录不打开它的令牌就看不出、也没有不花钱的查法的程序（CodeBuddy Code：登录在它自己会话里 /login，凭据在 local_storage 里，
# 文档没写状态命令）。没存 Key 时 check 回 untried、probe 回 state untried：要试一次才知道，不放会花额度的按钮
OWN_LOGIN_UNSEEN = ('codebuddy',)


def providers_for(program):
    """哪几家能跑在这个程序上（presets/onboard.json，按引导里的顺序），给「去填 Key」那个按钮挑。"""
    return [p['id'] for p in table() if any(program in w['programs'] or program == w.get('download') for w in p['billing'])]


def key_verdict(routes, program):
    """这个程序上存了 Key 的线路（引导、订阅接入存的都算）：用不花钱的办法问一次。没有回 None。"""
    rows = [r for r in routes.list() if r['harness'] == CHANNEL.get(program, program) and r['enabled'] and r['has_key']]
    if not rows:
        return None
    unknown = None
    for row in rows:
        if row['preset_id'] == 'custom' and row.get('checked') in ('ok', 'busy'):   # a custom subscription is switched on only once a short message got through
            return dict(state='ok', ready=True)
        if not FREE_CHECK(row['preset_id']) or not routes.at_vendor(row['preset_id'], row['harness'], row['endpoint']):   # a vendor's row at an address of the user's: its key is never asked of the vendor
            unknown = unknown or dict(state='quota-unknown', ready=True)
            continue
        key = routes.vault.read(routes._slot(row))
        found = key_check.check(row['preset_id'], key) if key else dict(ok=False, code='bad-key', why='')
        if found.get('ok') and found.get('code') != 'used-up':
            return dict(state='ok', ready=True)
        code = found.get('code') or 'unknown'
        unknown = unknown or dict(state=code if code in ('bad-key', 'wrong-kind', 'no-balance', 'used-up', 'offline', 'unreachable') else 'unknown',
                                  ready=False, why=found.get('why') or '', **({'resets_at': found['resets_at']} if found.get('resets_at') else {}))
    if unknown and unknown['state'] in ('bad-key', 'wrong-kind'):
        unknown['fix'] = dict(kind='key', providers=providers_for(program))
    elif unknown and unknown['state'] in ('offline', 'unreachable', 'unknown'):
        unknown['fix'] = dict(kind='retry')
    return unknown


def probe(program, signed=None, how=None, problem=None):
    """一个已装的程序现在能不能用（见上面 state 的说明）。signed、how、problem 是窗口那一半起程序问出来的登录状态（shell/onboard_programs.py 的 look）。
    不发任何要花钱的请求：Claude Code、Codex、Antigravity 用它们自己的登录检查；存的 Key 只有不花钱的问法才问；问不了的照实说额度要干活时才知道。"""
    from core import bases
    from tools import runtime_boot
    runtime_boot.install()
    routes = store()
    if program in HARNESS:   # 用它自己的登录跑：它自己的登录检查不连模型
        try:
            state, why = bases.get(HARNESS[program]).usable()
        except Exception:   # noqa: BLE001
            state, why = None, ''
        if state is True:
            return dict(state='ok', ready=True, why=why or '')
        if state is False:
            if 'API Key' in (why or '') or '云平台' in (why or ''):
                return dict(state='blocked', ready=False, why=why)
            return dict(state='signed-out', ready=False, why=why or '', fix=dict(kind='login-outside', program=program))
        return dict(state='unknown', ready=False, why=why or '', fix=dict(kind='retry'))
    if problem:
        return dict(state='unknown', ready=False, why=problem, fix=dict(kind='retry'))
    keyed = key_verdict(routes, program)
    if keyed and keyed['ready']:
        return keyed
    if program == 'kimi':
        kimi = bases.get('kimi')
        if kimi.account() or set(kimi.own_keys()) & set(kimi.runnable()):
            return dict(state='ok', ready=True)
        if kimi.own_keys():
            return dict(state='own-key', ready=False, fix=dict(kind='own-key', program='kimi'))
    if program == 'mcode' and signed is True:   # 它自己登录了 MiniMax 账号，或者它自己的设置里配了 Key（只看配没配）
        return dict(state='ok' if how != 'key' else 'quota-unknown', ready=True)
    if keyed:
        return keyed
    if program == 'opencode':   # 不填 Key 也有免费模型
        try:
            free = [m for m in bases.get('opencode').models() or [] if m.get('source') == 'opencode-free' or '免费' in str(m.get('title'))
                    or str(m.get('id', '')).endswith('-free')]
        except Exception:   # noqa: BLE001
            free = []
        if free and any('tried' in m for m in free):   # 真跑通过一句才算能用（core/bases/opencode.py 的 tried）；没试过的给「当场试一下」（try-free，不花钱）
            if any(m.get('tried') is True for m in free):
                return dict(state='ok', ready=True, why='free-models')
            failed = any(m.get('tried') is False for m in free)
            return dict(state='free-failed' if failed else 'untried-free', ready=False, why='free-models', fix=dict(kind='try-free', program='opencode'))
        if free:   # 还不会试的老核心：它自己列得出来就当能用，额度和排队干活时才知道
            return dict(state='quota-unknown', ready=True, why='free-models')
    if program == 'dsh':   # 它自己的无头设置里配了线路（用户自己的 Key）
        try:
            own = bases.get('dsh').models() or []
        except Exception:   # noqa: BLE001
            own = []
        if own:
            return dict(state='quota-unknown', ready=True, why='own-config')
    if program in SIGNED:   # Kimi Code、MiniMax Code：登录自家账号，或者填 Key
        return dict(state='signed-out', ready=False, fix=dict(kind='login', program=program, providers=providers_for(program)))
    if program in OWN_LOGIN_UNSEEN:   # 可能登录了自己的账号、也可能要 Key，只有试一次才知道：不带 fix（不放会花额度的按钮）
        return dict(state='untried', ready=False)
    return dict(state='no-key', ready=False, fix=dict(kind='key', providers=providers_for(program)))


def runs(program):
    from core import bases
    name = OWN.get(program, KEYED.get(program, program))
    try:
        return bases.get(name).usable()[0] is not False
    except Exception:
        return False


def check(provider, billing=None, program=None):
    """Can this vendor really be used here now: its program runs, and its key works (asked the free way, as save_key) or the program is
    logged in. {ok: True}, {ok: True, unverified: True} (a key kept that only a paid request could check: never asked, the home card's
    「当场试一下」 calls this again and again), {ok: True, code: 'no-balance', why} (a right key with no money, kept as save_key said), or {ok: False, code, why} with code no-program, no-key, signed-out, own-key, or key_check's.
    Nothing is sent to a model and nothing costs money."""
    from tools import runtime_boot
    runtime_boot.install()
    if provider in OWN:
        return dict(ok=True) if runs(provider) else dict(ok=False, code='no-program', why=SAY['no-program'].format(title=provider))
    item, way = entry(provider, billing)
    program = program or (way['programs'] + [way['download']])[0]
    if not runs(program):
        return dict(ok=False, code='no-program', why=SAY['no-program'].format(title=item['title']))
    routes = store()
    key = kept_key(routes, way['preset'])
    if key is None:
        if way.get('login') and program in SIGNED:
            if signed_in(program):
                return dict(ok=True)
            if own_key(program)['found']:   # set up with a key of its own, not agreed to yet: one yes, not a login
                return dict(ok=False, code='own-key', why=SAY['own-key'].format(program=program_title(program)))
            return dict(ok=False, code='signed-out', why=SAY['signed-out'].format(program=program_title(program)))
        if program in OWN_LOGIN_UNSEEN:   # 它可能用自己的账号登录过，也可能要填 Key：不花钱看不出来
            return dict(ok=False, code='untried', why='')
        return dict(ok=False, code='no-key', why=SAY['no-key'].format(title=item['title']))
    if not FREE_CHECK(way['preset']):   # 没有不花钱的问法（CodeBuddy；智谱、MiniMax 按量只能发一句才知道）：不花用户的钱，照实说存好了、干活时才知道
        return dict(ok=True, unverified=True)
    found = key_check.check(way['preset'], key)
    if found.get('code') == 'no-balance':   # kept and usable, as save_key said when it was stored
        return kept_no_balance(item, way)
    return dict(ok=True) if found.get('code') == 'unchecked' else found


def program_title(program):
    from core import bases
    return bases.get(KEYED.get(program, program)).title


class Seat:
    """One way a chosen vendor can fill a seat: its program (base), a model, whether it sees pictures. A model that runs on a key gets
    its route only when the seat is really taken (`model()`), so an unused one leaves nothing behind in the store."""
    def __init__(self, base, model, sees, title, make=None):
        self.base, self.name, self.sees, self.title, self.make = base, model, sees, title, make

    def model(self):
        return self.make() if self.make else self.name


def acp_offers(every=False):
    """The programs that speak ACP the guide lists as one more card each (tools/acp_seats.py listing): only those the user confirmed in the
    settings and tried, whose command has not changed since, ready when the keys they ask for are kept too. Confirming a whole command line is
    too much for a newcomer: it stays in the settings (the guide's view). every=True: every one found, for the settings and tests.
    Adding one takes a sheet, never a change here or in the page."""
    from tools import acp_seats, runtime_boot
    runtime_boot.install()
    return [dict(id=r['base'], title=r['title'], ready=r['usable'] and r['confirmed'] and r['tried'], keys=[s['name'] for s in r['secrets']],
                 why=r['why'], login='acp') for r in acp_seats.listing() if r['found'] and not r['problem'] and (every or (r['confirmed'] and r['tried']))]


def seats(choice, routes):
    """The seats a choice can fill: its main model, then the first other one that sees pictures; [] when this vendor is not connected
    (no key kept, its program not logged in or not running)."""
    from core import bases
    provider, program = choice['provider'], choice.get('program')
    if provider.startswith(OWN_PREFIX):   # 装好、自己配好了的程序（harnesses）：只用用户点过头的那一个模型，没点头不配（页面之外再拦一次）
        program = provider[len(OWN_PREFIX):]
        got = own_key(program) if program in HARNESSES else dict(agreed=False)
        if not got['agreed']:
            return []
        base = bases.get(program)
        return [Seat(program, got['model'], bool(base.sees_images(got['model'])), got['model'])]
    if provider == CUSTOM_ID:   # 「其他」：用户在新界面填的接口地址和 Key，存在订阅库里的那一条（save_custom）
        row = next((r for r in routes.list() if r['id'] == choice.get('route') and r['preset_id'] == 'custom'), None)
        if row is None or not row['usable'] or row['program'] not in KEYED:
            return []
        base = KEYED[row['program']]
        try:
            sees = bool(bases.get(base).sees_images(row['selector']))
        except Exception:   # noqa: BLE001  看不出来当看不了图
            sees = False
        return [Seat(base, row['selector'], sees, row['model'])]
    if provider.startswith('acp-'):   # a program that speaks ACP, from its sheet (core/bases/acp.py): its own login or the keys kept for it
        base = bases.get(provider) if provider in bases.ALL else None
        if base is None or base.usable()[0] is False:
            return []
        models = base.models() or [dict(id='', title=base.title)]
        return [Seat(provider, models[0]['id'], bool(base.sees_images(models[0]['id'])), models[0].get('title') or base.title)]
    if provider in OWN:
        base = bases.get(OWN[provider])
        models = (base.models() or []) if runs(provider) else []
        return [Seat(OWN[provider], m['id'], bool(base.sees_images(m['id'])), m.get('title') or m['id']) for m in models[:1]]
    _, way = entry(provider, choice['billing'])
    preset = routes.presets[way['preset']]
    program = program or pick(provider, choice['billing'], installed=list(KEYED))['program']
    key = kept_key(routes, way['preset'])
    if key is None and way.get('login') and program in SIGNED and signed_in(program):
        base = bases.get(program)
        names = base.runnable() if hasattr(base, 'runnable') else [m['id'] for m in base.models() or []]   # Kimi: never an alias its preflight stops
        return [Seat(program, names[0], bool(base.sees_images(names[0])), names[0])] if names else []
    if key is None or CHANNEL.get(program, program) not in [c['harness'] for c in preset['channels']] or not runs(program):
        return []
    out = []
    for model in preset['models']:
        if not out or ('image' in model['caps'] and len(out) == 1):
            make = lambda name=model['id']: route(routes, way['preset'], program, name, key)   # noqa: E731
            out.append(Seat(KEYED[program], model['id'], 'image' in model['caps'], model['id'], make))
    return out


def sees_needed(trade):
    """Does the role with this trade need to look at pictures (presets/roles.json needs_image_reading)?"""
    roles = read(PRESETS / 'roles.json')['roles']
    return any(r.get('trade') == trade and r.get('needs_image_reading') is True for r in roles)


def apply(choices):
    """The team new projects get, on what was just connected. Viola does most of the work: it goes on a plan when there is one (a
    plan does not charge per use), else the first chosen. A role that looks at pictures (the reviewer, presets/roles.json) goes only to
    a model that sees them; the reviewer also checks the others' results on its own, so it goes to another vendor than Viola when one
    sees pictures (a different model family catches more), else to another model of Viola's vendor, else to Viola's own model.
    When nobody chosen sees pictures it still gets a seat, and `note` tells the user what that means and what to do. Saved as the user's
    own default team (project.defaults), the same one the settings page shows; the team that comes with the software is left as it is."""
    from core.desk import project
    from tools import runtime_boot
    runtime_boot.install()
    routes = store()
    found = [(c, s) for c in choices if isinstance(c, dict) for s in [seats(c, routes)] if s]
    if not found:
        return dict(ok=False, why=SAY['nothing'])
    plan = lambda pair: 0 if pair[0].get('billing') == 'plan' or pair[0]['provider'] in OWN else 1   # noqa: E731
    viola_choice, viola_seats = min(found, key=plan)
    viola_seat = viola_seats[0]
    others = sorted((pair for pair in found if pair[0]['provider'] != viola_choice['provider']), key=plan)
    seeing = ([(c, s) for c, ss in others for s in ss if s.sees] + [(viola_choice, s) for s in viola_seats[1:] if s.sees]
              + [(viola_choice, viola_seat)] * viola_seat.sees)
    usual = json.loads(project.TEAM.read_text(encoding='utf-8'))
    team, shown, blind = {}, [], []
    for name, info in usual['team'].items():
        chosen = seeing[0] if seeing else None
        if chosen is None:
            chosen = (viola_choice, viola_seat)
            blind += [info.get('title') or name] if sees_needed(info.get('trade')) else []
        team[name] = dict(info, base=chosen[1].base, model=chosen[1].model())
        shown.append(dict(title=info.get('title') or name, provider=chosen[0]['provider'], model=chosen[1].title))
    viola = dict(usual['viola'], base=viola_seat.base, model=viola_seat.model())
    with tempfile.TemporaryDirectory() as folder:
        path = Path(folder) / 'team.json'
        path.write_text(json.dumps(dict(viola=viola, team=team, plugins=usual['plugins']), ensure_ascii=False), encoding='utf-8')
        project.defaults('set', str(path))
    out = dict(ok=True, team=[dict(title=VIOLA, provider=viola_choice['provider'], model=viola_seat.title), *shown])
    return dict(out, note=SAY['blind'].format(who='、'.join(blind))) if blind else out


def try_free(model=None):
    """Ask one of OpenCode's free models one short sentence here and keep how it went (core/bases/opencode.py try_free): after it
    OpenCode counts as usable or says why not. {ok: True} or {ok: False, code, why}. Costs nothing."""
    from core.bases.base import Stop
    from core.bases.opencode import FREE, OpenCode
    from tools import runtime_boot
    runtime_boot.install()
    if not runs('opencode'):
        return dict(ok=False, code='no-program', why=SAY['no-program'].format(title='OpenCode'))
    try:
        done = OpenCode().try_free(model or FREE)
    except Stop:
        return dict(ok=False, code='not-free', why=SAY['not-free'])
    return dict(ok=True) if done['ok'] else dict(ok=False, code='free-failed', why=SAY['free-failed'])


OWN_PREFIX, CUSTOM_ID = 'own-', 'custom'   # 新界面的两种选法：own-<程序> 装好自己配好的程序，custom「其他」（自己填接口地址和 Key）
CUSTOM_PROGRAM = 'opencode'   # 「其他」默认用 OpenCode 来跑；没装时页面先走软件代装（shell/onboard_install.py，核对校验值）


def custom_routes():
    """订阅库里用户自己填地址的那几条（新界面「其他」底下列的）：{id, name, model, host, program, usable, why}，不带 Key。"""
    from urllib.parse import urlsplit
    return [dict(id=r['id'], name=r['name'], model=r['model'], host=urlsplit(r['base_url'] or r['endpoint']).hostname or '', program=r['program'],
                 usable=bool(r['usable']), why=r['why'] or '')
            for r in store().list() if r['preset_id'] == 'custom']


def save_custom(base_url, key, model=''):
    """新界面「其他」：先试一次（列模型，填了模型名再发一句很短的话，tools/relay_check.py），试通了才存进订阅库（Key 进 Windows 凭据库，
    和设置里的「自定义订阅」同一份），按量付费、用 OpenCode 跑。同一个地址以前从这里存过的那条换成新的。试不通什么都不留。
    {ok: True, route, name, model} 或 {ok: False, code, why, models}（code 见 relay_check.WHY；pick-model 时 models 是能选的模型）。"""
    from urllib.parse import urlsplit
    from shell.routes_store import installed
    from tools.key_helper import Vault
    require(isinstance(base_url, str) and isinstance(key, str) and isinstance(model, str), '先把接口地址和 API Key 填上。')
    if not installed(CUSTOM_PROGRAM):
        return dict(ok=False, code='no-program', why=SAY['no-program'].format(title='OpenCode'), models=[])
    try:
        key = Vault.clean(key)
    except ValueError as error:
        return dict(ok=False, code='bad-key', why=str(error), models=[])
    routes = store()
    model = model.strip()
    tried = routes.probe(dict(base_url=base_url.strip(), model=model), key=key, list_only=not model)   # 一次：没填模型只列模型、一句话都不发，填了发一句很短的话；什么都不存
    if not tried.get('ok') or not model:
        return dict(ok=False, code=tried.get('code') or 'unreachable', why=tried.get('why') or '', models=list(tried.get('models') or [])[:200])
    host = urlsplit(tried.get('base_url') or base_url.strip()).hostname or base_url.strip()
    name = host[:80]
    # 同一个地址（主机不分大小写、路径照原样）、同一个模型以前从这里存过：原地换 Key，编号不变，用着它的项目不断；别的一条都不删
    same = next((r for r in routes.list() if r['preset_id'] == 'custom' and r['name'] == name and r['harness'] == CUSTOM_PROGRAM
                 and r['model'] == model and any(same_address(r.get('base_url') or '', u) for u in (base_url, tried.get('base_url') or base_url))), None)
    if same is not None:
        row = routes.set_key(same['id'], key, endpoint=routes.get(same['id'])['endpoint'], tried=tried)
    else:
        checker, routes.checker = routes.checker, (lambda *a, **k: tried)   # 刚试过：存的时候不再发第二句
        try:
            row = routes.save(dict(preset_id='custom', harness=CUSTOM_PROGRAM, base_url=base_url.strip(), model=model, protocol=tried.get('protocol') or '',
                                   enabled=True, name=name), key=key, approve_metered=True)   # 页面那一行写着按量付费，用户自己填 Key 点保存就是点头
        finally:
            routes.checker = checker
    return dict(ok=True, route=row['id'], name=row['name'], model=row['model'], usable=bool(row['usable']), why=row['why'] or '')


def same_address(a, b):
    """两个接口地址是不是同一个：协议和主机不分大小写，路径照原样（/TeamA/v1 和 /teama/v1 是两个），末尾的 / 不算。"""
    from urllib.parse import urlsplit
    x, y = (urlsplit(str(u).strip().rstrip('/')) for u in (a, b))
    return (x.scheme.lower(), (x.hostname or ''), x.port, x.path, x.query) == (y.scheme.lower(), (y.hostname or ''), y.port, y.path, y.query)


def dispatch(op, p):
    fields = {'offers': set(), 'pick': {'provider', 'billing', 'installed', 'failed'}, 'has-key': {'provider', 'billing'},
              'save-key': {'provider', 'billing', 'key', 'unverified', 'program'}, 'check': {'provider', 'billing', 'program'}, 'apply': {'choices'},
              'try-free': {'model'}, 'harnesses': set(), 'custom-routes': set(), 'save-custom': {'base_url', 'key', 'model'},
              'own-key': {'program'}, 'allow-own': {'program', 'model'}, 'probe': {'program', 'signed', 'how', 'problem'}}
    require(op in fields and isinstance(p, dict) and p.keys() <= fields[op], '不认识这项接入操作。')
    if op == 'offers':
        return offers()
    if op == 'pick':
        return pick(p.get('provider'), p.get('billing'), p.get('installed') or (), p.get('failed') or ())
    if op == 'has-key':
        return has_key(p.get('provider'), p.get('billing'))
    if op == 'save-key':
        return save_key(p.get('provider'), p.get('billing'), p.get('key'), bool(p.get('unverified')), p.get('program'))
    if op == 'check':
        return check(p.get('provider'), p.get('billing'), p.get('program'))
    if op == 'try-free':
        return try_free(p.get('model'))
    if op == 'harnesses':
        return harnesses()
    if op == 'custom-routes':
        return custom_routes()
    if op == 'save-custom':
        return save_custom(p.get('base_url'), p.get('key'), p.get('model') or '')
    if op == 'own-key':
        return own_key(p.get('program'))
    if op == 'probe':
        return probe(p.get('program'), p.get('signed'), p.get('how'), p.get('problem'))
    if op == 'allow-own':
        return allow_own(p.get('program'), p.get('model'))
    require(isinstance(p.get('choices'), list), '不认识这项接入操作。')
    return apply(p['choices'])


def main():
    # Only fixed sentences and public fields come out of this process: never a key, a path or a program's own words.
    try:
        from tools.acp_seats import owner_only
        owner_only()   # a member's process may not act as the user here: agree to a key, pick programs, set the team
        request = json.loads(sys.stdin.read(24_577))
        require(isinstance(request, dict) and isinstance(request.get('op'), str), '不认识这项接入操作。')
        result = {'ok': True, 'value': dispatch(request['op'], request.get('payload', {}))}
    except (json.JSONDecodeError, UnicodeError):
        result = {'ok': False, 'error': '接入设置读不出来。'}
    except ValueError as error:
        result = {'ok': False, 'error': str(error)}
    except PermissionError as error:   # owner_only: one sentence for whoever asked
        result = {'ok': False, 'error': str(error)}
    except OSError:
        result = {'ok': False, 'error': '接入设置没能保存或读取。请稍后再试。'}
    except Exception:   # noqa: BLE001  anything else: a fixed sentence, never the program's own words
        result = {'ok': False, 'error': '接入出了点问题，请再试一次。'}
    print(json.dumps(result))   # escaped: the same line whatever the console's code page


if __name__ == '__main__':
    main()
