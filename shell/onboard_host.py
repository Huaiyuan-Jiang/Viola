"""第一次打开时的引导：主进程（shell/onboard-ipc.cjs）每个请求起一次这个进程。

python -B -m shell.onboard_host       标准输入一行 {op, payload}，标准输出一行 {ok:true, value} 或 {ok:false, error}（error 是一句给人看的中文）
python -B -m shell.onboard_host login <程序编号>
                                       在后台起这个程序自己的网页登录（不弹终端窗口），标准输出一行一个 JSON：{"url": 登录网址, "opened": 它自己开了浏览器没有}、
                                       {"done": true, "signedIn": true|false}。主进程只打开清单里那几家的网址。

各家能怎么付钱、拿 Key 的网址、每家用哪个程序、Key 怎么测怎么存、新项目默认一组，都在核心那边的 tools/onboard.py
（offers、pick、has_key、save_key、check、apply），这里只认程序、把两边接起来。Key 只经标准输入进来、交给 save_key，不写日志、不回给页面。
"""
import importlib
import json
import os
from pathlib import Path
import re
import shutil
import subprocess
import sys
import threading

# 窗口回执的钥匙（apply 和会写程序位置、找程序记录、允许的线路的几种请求会带来，见 WRITES）：先从环境里拿掉，找程序、登录起的进程都拿不到，写之前才交给核心（hand_key）
WINDOW_KEY = os.environ.pop('CREATOR_WINDOW_KEY', '')
ROOT = Path(__file__).resolve().parent.parent
if str(ROOT) not in sys.path:
    sys.path.insert(0, str(ROOT))
from shell import onboard_programs as programs  # noqa: E402
from shell.onboard_install import SIZE_MB, TITLES as INSTALLABLE, bring_back, online  # noqa: E402

# 本机已经登录好、不用做任何事就能用的别家（不在核心的 offers 里，这里补上）
SIGNED = {'claude': 'Claude', 'codex': 'ChatGPT', 'agy': 'Gemini（Antigravity）', 'gemini': 'Gemini 命令行版'}
EVERY = ('claude', 'codex', 'agy')   # scan 带 all:true 时一定列出的本机登录类程序（只有新界面带；引导页不带，列法和以前一样）
# codex 开微软商店的 ChatGPT 应用（它自带 Codex，最省事；商店 ID 9PLM9XGG6VKS），agy 开 Antigravity 下载页（命令行版 agy 在那里）
# 程序的官网（页面「去官网下载」）：只开这几个
PAGES = {'mcode': 'https://platform.minimaxi.com/docs/guides/minimax-code',
         'dsh': 'https://github.com/deepseek-ai/deepseek-harness', 'opencode': 'https://opencode.ai/download',
         'codebuddy': 'https://www.codebuddy.cn/cli/', 'claude': 'https://code.claude.com/docs/en/setup',
         'codex': 'https://apps.microsoft.com/detail/9PLM9XGG6VKS', 'agy': 'https://antigravity.google/download',
         'gemini': 'https://github.com/google-gemini/gemini-cli', 'ffmpeg': 'https://ffmpeg.org/download.html'}
if sys.platform == 'darwin':   # 苹果没有微软商店：开 ChatGPT 桌面版（自带 Codex）的官方下载页，和按钮上写的一样；MiniMax 那一页官网搬了家，旧地址是 404
    PAGES.update(codex='https://chatgpt.com/codex/', mcode='https://platform.minimaxi.com/docs/m-plan/minimax-code')
# 网页登录：程序编号 -> (登录命令, 登录网址允许的域名, 它自己会不会开浏览器)。都不弹终端。
# MiniMax Code 带 --no-browser 只打印「Open: 网址」，由主进程开。
LOGIN = {'mcode': (['login', '--region', 'cn', '--no-browser'], ('minimaxi.com', 'minimax.cn', 'minimax.chat', 'minimaxi.chat'), False)}
LOGIN_WAIT = 15 * 60
OPS = ('home-key', 'look', 'scan', 'find', 'key', 'check', 'apply', 'url', 'own-key', 'remember', 'where', 'probe', 'try-free', 'custom')
OWN_PREFIX, CUSTOM_ID = 'own-', 'custom'   # 新界面：own-<程序> 装好、自己配好了的程序（排最前）；custom「其他」，自己填接口地址和 Key（和 tools/onboard.py 同名）
HARNESS_PROGRAMS = ('opencode', 'dsh')   # tools/onboard.py 的 HARNESSES：认得出它自己配好了什么的程序
FAIL = '这一步没做成，再试一次。'


def engine():
    """核心那边的 tools/onboard.py。CREATOR_ONBOARD_CORE 可以换成别的模块（只给测试用）。"""
    return importlib.import_module(os.environ.get('CREATOR_ONBOARD_CORE') or 'tools.onboard')


def card(pid, found):
    """页面上「这一家靠哪个程序」的那一块。"""
    if not pid:
        return None
    have = found.get(pid)
    title = programs.PROGRAMS[pid]['title'] if pid in programs.PROGRAMS else pid
    return dict(id=pid, title=title, installed=bool(have), sizeMB=None if have else SIZE_MB.get(pid))


def quick():
    """只找文件、不起任何程序的快速版（存 Key、试用、配团队时选程序用）：{编号: {signedIn: None}}。和页面清单看得见的是同一批（visible），
    不会换成页面上没说过的、用户自己装的另一个。"""
    return {pid: dict(signedIn=None) for pid in visible()[0]}


def visible():
    """(能认的程序编号, 其中能起它问它自己登录的)：点过头是电脑上找得到的全部；没点头只有用户指过的、软件代装的和正在用的那几家，能问登录的只有直接用它自己登录的。"""
    from core.bases import consent
    if consent.answer():
        return ([pid for pid in programs.PROGRAMS if programs.locate(pid)],) * 2
    used, own = in_use()
    ours = programs.own_only()
    return [pid for pid in programs.PROGRAMS if pid in ours or pid in used and programs.locate(pid)], own


def keep_ours(prog):
    """没点头的人接这一家，用的就是页面上说的那一份：记下来，以后起的也是它（core/bases/consent.py 的 copy_for），不换成 PATH 上他自己装的另一份。"""
    if prog not in in_use()[0]:
        programs.keep_bundled(prog)


def let_use(pid, got):
    """没点头的人点了只看这一家，看到了（got 带 path、via）：记成他指过的，之后认得，起的也是它（PATH 上没有的不记就找不到）。记不下来（文件在项目里之类）回 False，不能说它能用。"""
    from core.bases import consent
    from shell import program_finder
    if consent.answer() or got['via'] in ('own', 'remembered', 'bundled') or pid in in_use()[0]:
        return True
    kept = program_finder.remember(pid, got['path'])
    program_finder.forget_cache()
    return bool(kept.get('ok'))


def installed_map(found):
    return {pid: dict(signedIn=v.get('signedIn')) for pid, v in found.items()}


def billing_of(core, offer, given=None):
    """用户这一家用的是哪种付费方式：页面给了就用；没给时用已经存了 Key 的那种，都没存就第一种。"""
    kinds = [b['kind'] for b in offer.get('billing') or []]
    if given in kinds:
        return given
    for kind in kinds:
        try:
            if core.has_key(offer['id'], kind):
                return kind
        except Exception:   # noqa: BLE001  查不出来当没存
            pass
    return kinds[0] if kinds else None


def offer_of(core, provider):
    return next((o for o in core.offers() if o.get('id') == provider), None)


def chosen(core, provider, found, billing=None, failed=()):
    """(付费方式, 程序编号)：本机已登录的别家就用同名程序。"""
    if provider in SIGNED or provider.startswith('acp-'):   # acp-<编号>：按接入单接进来的程序，自己登录或用存好的 Key
        return None, provider
    if provider.startswith(OWN_PREFIX) and provider[len(OWN_PREFIX):] in HARNESS_PROGRAMS:   # 装好、自己配好了的程序：用它自己的配置
        return None, provider[len(OWN_PREFIX):]
    if provider == CUSTOM_ID:   # 「其他」：按量，OpenCode 跑
        return 'metered', 'opencode'
    offer = offer_of(core, provider)
    if offer is None:
        raise ValueError('没有这一家。')
    kind = billing_of(core, offer, billing)
    got = core.pick(provider, kind, installed_map(found), failed=tuple(failed))
    return kind, (got or {}).get('program')


def agreed(core, prog):
    """用户同意过用这个程序自己设置里配的 API Key 没有（核心 own_key；核心那一半没有这一项时当没同意）。"""
    try:
        return bool(core.own_key(prog).get('agreed')) if hasattr(core, 'own_key') else False
    except Exception:   # noqa: BLE001  查不出来当没同意，页面会再问一次
        return False


def seen_here(found):
    """装了也接不了的桌面软件（onboard_programs.DESKTOP），按引导里能走通的那一家归好：{那一家: [{id, title, why}]}。"""
    out = {}
    for v in found.values():
        if v.get('usable') is False and v.get('instead'):
            out.setdefault(v['instead'], []).append(dict(id=v['id'], title=v['title'], why=v['why']))
    return out


def short_path(path):
    """路径给页面看：用户目录换成 ~（只是位置，不是文件内容；反馈带走前另有脱敏）。"""
    text = str(path)
    home = str(Path.home())
    return '~' + text[len(home):] if home and text.lower().startswith(home.lower()) else text


DIAG_TITLE = {'agy': 'Antigravity 命令行版（agy）'}   # 说明里写清要的是命令行版，不和桌面软件、编辑器混


def diag(pid, have, seen=()):
    """本机 AI 那几张卡没认出来时给页面看的：软件找的是哪个程序、按顺序在哪找过、结果是什么。
    {program 命令名, title 程序名, looked: [{code 哪一处, at: [具体位置], hit}], found: {where, version} 或 None, failed: [{where, why}],
     seen: [{id, title}] 认出来的同一家桌面软件（它里面没带这个程序）}。位置里的用户目录写成 ~；不打开任何文件。"""
    from shell import program_finder
    from core.bases import base as core_base
    spec = program_finder.spec_of(pid)
    have = have or {}
    via = have.get('via')
    upto = program_finder.SOURCES[:program_finder.SOURCES.index(via) + 1] if via in program_finder.SOURCES else program_finder.SOURCES
    at = {'places': [short_path(program_finder.expand(p)) for p in spec.get('places', ()) if program_finder.expand(p)],
          'carried': [('store:' + row[1].rpartition('_')[0]) if row[0] == 'store' else short_path(program_finder.expand(row[1]) or row[1])
                      for row in core_base.CARRIED.get(pid, ())],
          'bundled': [short_path(program_finder.programs_dir() / spec['bundled'][0])] if spec.get('bundled') else []}
    looked = [dict(code=s, at=[a for a in at.get(s, []) if a], hit=s == via) for s in upto if s != 'bundled' or spec.get('bundled')]
    return dict(program=spec['names'][0], title=DIAG_TITLE.get(pid, spec['title']), looked=looked,
                found=dict(where=short_path(have['path']), version=have.get('version')) if have.get('path') and have.get('version') else None,
                failed=[dict(where=short_path(f.get('path') or ''), why=str(f.get('why') or '')) for f in have.get('failed') or []],
                seen=[] if have.get('path') else [dict(id=s['id'], title=s['title']) for s in seen])   # 找到了程序（哪怕在桌面软件里）就不说「桌面软件里没带」


def broken_of(found):
    """找到了却起不来的程序（look 的第一份查不出版本、别处也没有起得来的）：引导当成没装、重新下载，并说清为什么。"""
    return [pid for pid, v in found.items() if pid in programs.PROGRAMS and v.get('version') is None and v.get('failed')]


def providers(core, found, failed=(), look=True, also=(), every=False, own_programs=()):
    out = []
    broken = broken_of(found)
    mine = {pid: v for pid, v in installed_map(found).items() if pid not in broken}
    seen = seen_here(found)
    for offer in core.offers():
        pid, bills, ready = offer['id'], [], False
        for b in offer.get('billing') or []:
            got = core.pick(pid, b['kind'], mine, failed=tuple(failed)) or {}
            prog = got.get('program')
            entry = dict(kind=b['kind'], name=b.get('name') or '')
            if b.get('login'):
                entry['login'] = b['login']
            entry['program'] = card(prog, {k: v for k, v in found.items() if k not in broken})
            if prog and not entry['program']['installed'] and hasattr(core, 'why_download'):   # 一定要另装时，说清为什么不用电脑上已有的
                try:
                    why = core.why_download(pid, b['kind'], list(mine), broken)
                except Exception:   # noqa: BLE001  说不出原因就只是少一句
                    why = None
                if why:
                    entry['program']['why'] = dict(code=why['code'], have=[programs.PROGRAMS[h]['title'] for h in why.get('have') or [] if h in programs.PROGRAMS])
            bills.append(entry)
            have = found.get(prog) if prog else None
            entry['ready'], entry['keyed'] = False, False   # 每种付费方式各有自己的「能不能用」（新界面把套餐和 API 分开列）；provider 的 ready 仍是它们的并
            if have:
                login = b.get('login') or offer.get('login')
                try:
                    keyed = core.has_key(pid, b['kind'])
                except Exception:   # noqa: BLE001
                    keyed = False
                entry['keyed'] = bool(keyed)
                # 程序自己设置里配的是 API Key（可能按量花钱）：用户点过头才算能用，没点头时这一种付费方式带 ownKey，页面问一次
                own = login == 'app' and have.get('signedIn') is True and have.get('how') == 'key'
                if own and not agreed(core, prog):
                    entry['ownKey'] = True
                entry['ready'] = bool(keyed or (login == 'app' and have.get('signedIn') is True and not entry.get('ownKey')))
                ready = ready or entry['ready']
                if have.get('problem'):   # 认不出它登录了没有：说是哪一种（等不到回话、它报错、输出认不出来），不当成没登录
                    entry['problem'] = have['problem']
        row = dict(id=pid, title=offer.get('title') or pid, ready=ready, login=offer.get('login') or 'key', billing=bills,
                   program=bills[0]['program'] if bills else None)
        # 一定要另装的那种付费方式：同一家另一种付费方式能用电脑上已有的程序时，给出这条路（智谱套餐要 OpenCode，按量能用已有的 DeepSeek Harness）
        for e in bills:
            g = e.get('program') or {}
            if g.get('why') and not g.get('installed'):
                alt = next((x for x in bills if x is not e and (x.get('program') or {}).get('installed')), None)
                if alt:
                    g['why']['alt'] = dict(billing=alt['kind'], name=alt['name'], program=alt['program']['title'])
        if pid in seen:   # 这台电脑上装着、但接不了的桌面软件，靠这一家走通（如 Zcode 靠智谱 GLM）
            row['seen'] = seen[pid]
        out.append(row)
    listed = {r['id'] for r in out}
    try:   # 会说 ACP、本机找得到的程序（用户选了「不用看」时不列，look=False）（接入单在 presets/acp 或用户自己加的），新接一家只加接入单，这里和页面都不用改
        # 引导里能看完整启动命令、收用户的同意（ui/onboard.js 的 drawAcp），没确认过的也列出来，卡片上写「用之前要你看一眼它的启动命令」
        more = core.acp_offers(every=True) if look and hasattr(core, 'acp_offers') else []
    except Exception:   # noqa: BLE001  列不出来就只是少几行
        more = []
    for row in more:
        if row['id'] not in listed:
            out.append(dict(row, billing=[], program=dict(id=row['id'], title=row['title'], installed=True, sizeMB=None)))
    # 本机登录好就能用的那几家（Claude、ChatGPT、Gemini）：能用的直接列；装了却用不了的、用户不让看还没看过的、点过却没找到的也列上，
    # 带 look 说是哪一种（unseen 没看过、missing 没找到、signed-out 没登录、api-key 用的是 API Key、unknown 看不出），页面点一下只看这一个（also）
    for pid, title in SIGNED.items():
        if pid in listed:
            continue
        have = found.get(pid)
        if have and have.get('signedIn') is True and pid not in broken:   # 起不来的那份说「已登录」也不算能用
            out.append(dict(id=pid, title=title, ready=True, login='app', billing=[], program=card(pid, found)))
            continue
        if have or not look or pid in also or pid in seen or (every and pid in EVERY):   # every：新界面要把 Claude、ChatGPT（Codex）、Gemini（AGY）都列出来，没找到的也列，说没找到
            state = ('unseen' if (not have or have.get('unseen')) and not look and pid not in also else 'missing' if not have else 'broken' if pid in broken
                     else 'api-key' if have.get('how') == 'key' else 'signed-out' if have.get('signedIn') is False else 'unknown')
            row = dict(id=pid, title=title, ready=False, login='app', billing=[], program=card(pid, found), look=state)
            if state != 'unseen':   # 没认出来、认出来用不了时：找了什么、在哪找、结果（页面「为什么没认出来？」）
                try:
                    row['diag'] = diag(pid, have, seen.get(pid, ()))
                except Exception:   # noqa: BLE001  说不清在哪找过只是少这一块
                    pass
            if pid in seen:
                row['seen'] = seen[pid]
            out.append(row)
    if every:   # 只有新界面带：最前面那一组（装好、自己配好了的程序）和按量那一行最右边的「其他」
        out += own_rows(core, found if look else {k: v for k, v in found.items() if k in own_programs}, broken) + [custom_row(core, {k: v for k, v in found.items() if k not in broken})]   # 起不来的 OpenCode 不算装好（「其他」要先装好它）；用户没点头让看：不起他电脑上的程序去问配了什么，只问他已经在用自己配置的那几个（own_programs）
    return out


def own_rows(core, found, broken):
    """这台电脑上认出来（找到、起得来，program_finder 的安全规矩照旧）、自己配好了账号或 Key 的程序：一个程序一行，id own-<程序>。
    ready 只在用户点过头（允许的线路.json 里有它问的那个模型）时为真；没点头带 own，页面问一次。没配好的不列。"""
    if not hasattr(core, 'harnesses'):
        return []
    here = [pid for pid in HARNESS_PROGRAMS if pid in found and pid not in broken]   # 引导找到、起得来的才去问；一个都没有就不起任何程序
    if not here:
        return []
    try:
        rows = core.harnesses(here)
    except Exception:   # noqa: BLE001  列不出来就只是少几行
        return []
    out = []
    for h in rows:
        pid = h.get('program')
        if pid not in HARNESS_PROGRAMS or pid not in found or pid in broken:
            continue
        out.append(dict(id=OWN_PREFIX + pid, title=h.get('title') or pid, ready=bool(h.get('agreed')), login='own', billing=[], program=card(pid, found),
                        own=dict(model=h.get('model'), models=h.get('models') or 0, agreed=bool(h.get('agreed')))))
    return out


def custom_row(core, found):
    """「其他」：订阅库里自己填地址的那几条（不带 Key），和跑它要的 OpenCode 装没装。有一条能用就 ready。"""
    try:
        routes = core.custom_routes() if hasattr(core, 'custom_routes') else []
    except Exception:   # noqa: BLE001
        routes = []
    routes = [r for r in routes if isinstance(r, dict) and isinstance(r.get('id'), str)]
    return dict(id=CUSTOM_ID, title=CUSTOM_ID, ready=any(r.get('usable') for r in routes), login='key', billing=[], program=card('opencode', found),
                routes=[{k: r.get(k) for k in ('id', 'name', 'model', 'host', 'usable', 'why')} for r in routes])


# 核心的底座名 -> 引导里的程序编号：用户已经在小薇里接好、正在用的那几家，没点头也照常认（只认这几个）
SEAT_PROGRAMS = {'antigravity': 'agy', 'claude_route': 'claude', 'dsh_key': 'dsh', 'opencode_key': 'opencode', 'mcode_key': 'mcode', 'codebuddy_key': 'codebuddy'}


def in_use():
    """(正在用的程序编号, 其中直接用它自己登录和配置的)：接的是用户填的 Key 的（xxx_key、claude_route）只在第一份里，不许拿它去问他自己登录了没有。"""
    from tools import runtime_boot
    names = runtime_boot.looks().using().start
    ids = {SEAT_PROGRAMS.get(name, name) for name in names}
    return [pid for pid in programs.PROGRAMS if pid in ids], [pid for pid in programs.PROGRAMS if pid in {'agy' if name == 'antigravity' else name for name in names}]


def look(payload):
    """用户答了「看不看电脑上已装的 AI」（引导、选 AI 那一页、设置里的开关）：只记下来，不找。"""
    yes = payload.get('look')
    if not isinstance(yes, bool):
        raise TypeError
    programs.remember_look(yes)
    return dict(look=yes)


def scan(payload):
    failed = [p for p in (payload.get('failed') or []) if isinstance(p, str)]
    with_net = threading.Thread(target=lambda: box.append(online()), daemon=True)
    box = []
    with_net.start()
    # 照用户记下的那个回答（op look）：答了让看才找。没答、答了不看：只认软件自己代装在 programs 下面的和正在用的那几家，别的不找、不起
    from core.bases import consent
    see = consent.answer() is True and payload.get('look') is not False
    bring_back(programs.programs_dir())   # 上次重装换到一半就退出的，先把旧的挪回原处再认
    found, own = programs.scan() if see else programs.own_only(), ()
    if see:
        programs.on_path()   # 刚找到的 ACP 程序（PATH 以外的），下面列接入单（acp_offers）时就找得到
    else:
        used, own = in_use()
        for pid in used:
            if got := programs.look(pid) if pid in own else programs.seen_only(pid):
                found[pid] = got
    # also：用户在选家那一屏点了 Claude、ChatGPT、Gemini 的卡，同意只看这一个程序（不让看全部时也算数）
    also = [p for p in (payload.get('also') or []) if p in SIGNED]
    for pid in also:
        got = programs.look(pid)
        if got and (got['version'] is None or let_use(pid, got)):   # 起不来的照样列出来说为什么
            found[pid] = got
        else:
            found.pop(pid, None)
    try:
        rows = providers(engine(), found, failed, see, also, every=payload.get('all') is True, own_programs=own)
    except ImportError:
        rows = []   # 核心那一半还没装上：只列程序，页面会说没有能用的
    with_net.join(6)
    return dict(online=box[0] if box else None, saved=not consent.answer() and consent.settled(),   # saved：没点头，软件里却存着他的东西（哪怕认不准）：页面不说「还没接上 AI」；点过头的照找到的说
                programs=[dict(id=v['id'], title=v['title'], signedIn=v['signedIn'], version=v['version'],
                               **{k: v[k] for k in ('how', 'problem', 'usable', 'why', 'instead') if v.get(k) is not None}) for v in found.values()],
                providers=rows, asr=dict(installed=programs.asr_ready(), sizeMB=SIZE_MB['asr']))


def find(payload):
    """装之前看一眼：这个程序现在找得到吗（用户自己去官网装好了，按「装好了，再找一次」）。"""
    pid = payload.get('program')
    if pid == 'asr':   # 本机转写：要的文件都在才算装好
        return dict(installed=programs.asr_ready(), installable=True)
    from shell import program_finder
    if pid == 'ffmpeg':   # 处理视频的工具：ffmpeg 和 ffprobe 都在、起得来才算有。只认软件进程的 PATH 和软件自带的那份（别处找到的旧 ffmpeg
        # 不能顶掉软件自带的，只做退路）；别处找到的照样记下来给设置看
        here = ('own', 'remembered', 'path', 'bundled')
        found = {n: program_finder.find(n, verify=True, sources=here) for n in ('ffmpeg', 'ffprobe')}
        seen = {n: program_finder.find(n) for n in ('ffmpeg', 'ffprobe')}
        program_finder.record(dict(program_finder.last_record().get('programs') or {}, **{n: dict(seen[n] if not v['path'] else v, title=n) for n, v in found.items()}))
        return dict(installed=all(v['path'] for v in found.values()), installable=True)
    if pid not in programs.PROGRAMS:
        raise ValueError('没有这个程序。')
    from core.bases import consent
    # 没点头让看电脑上的 AI：只认他指过的、软件代装的，和正在用的那一家，不去翻、不去起他自己装的。页面上写明了先看有没有、他点了的（look）照看，
    # 找到的记成他指过的，之后认得、起的也是它；记不下来就当没有，另装一份
    yes = consent.answer() is True
    see = yes or payload.get('look') is True or pid in in_use()[0]
    got = program_finder.find(pid, verify=True, **({} if see else {'sources': ('own', 'remembered', 'bundled')}))   # 起得来才算有：电脑上那份起不来（scan 说 broken）时点「安装」要真的另装一份，不能回「已经有了」
    if got['path'] and not let_use(pid, got):
        got = dict(got, path=None)
    out = dict(installed=bool(got['path']), installable=pid in INSTALLABLE)
    if got['path'] and got['via'] != 'bundled':   # 在用户电脑上找到的（不是软件以前代装的）：页面写「在你电脑上找到了」和在哪
        out['where'] = short_folder(got['path'])
    return out


def short_folder(path):
    """程序所在的文件夹，用户目录换成 ~，给页面看（只是位置，不是文件内容）。"""
    folder = str(Path(path).parent)
    home = str(Path.home())
    return '~' + folder[len(home):] if home and folder.lower().startswith(home.lower()) else folder


def key(payload):
    core = engine()
    provider, billing, secret = payload.get('provider'), payload.get('billing'), payload.get('key')
    if not isinstance(provider, str) or not isinstance(billing, str) or not isinstance(secret, str):
        raise ValueError('先把 API Key 贴进来。')
    _, prog = chosen(core, provider, quick(), billing)
    keep_ours(prog)
    return core.save_key(provider, billing, secret, unverified=payload.get('unverified') is True, program=prog)


def check(payload):
    core = engine()
    provider = payload.get('provider')
    if not isinstance(provider, str):
        raise ValueError('没有这一家。')
    kind, prog = chosen(core, provider, quick(), payload.get('billing'))
    return core.check(provider, kind, prog)


def apply(payload):
    core = engine()
    ids = payload.get('providers')
    if not isinstance(ids, list) or not ids or not all(isinstance(i, str) for i in ids):
        raise ValueError('至少要有一家能用。')
    found = quick()
    choices = []
    billings = payload.get('billings') if isinstance(payload.get('billings'), dict) else {}   # 新界面：同一家的套餐和 API 分开选，选了哪种就用哪种；没给的照旧（已存 Key 的那种，没存就第一种）
    route = payload.get('route')   # 「其他」用的是哪一条（订阅库的编号）
    for provider in ids:
        kind, prog = chosen(core, provider, found, billings.get(provider))
        choices.append(dict(provider=provider, billing=kind, program=prog, **({'route': route} if provider == CUSTOM_ID and isinstance(route, str) else {})))
    hand_key()
    for c in choices:
        keep_ours(c['program'])
    return core.apply(choices)


def hand_key():
    """配好的团队写进核心用户目录的 默认项目.json（只有用户能改）：交给核心窗口的钥匙，有成员正在干活，一轮结束也不被改回。"""
    import core
    from core.gate import facts
    core.WINDOW_KEY = core.WINDOW_KEY or WINDOW_KEY
    facts.WINDOW_KEY = facts.WINDOW_KEY or WINDOW_KEY


def url(payload):
    """要在浏览器里打开的网址：这家拿 API Key 的页面（核心的清单），或者这个程序的官网。只回 https。"""
    if 'program' in payload:
        page = PAGES.get(payload.get('program'))
    else:
        offer = offer_of(engine(), payload.get('provider'))
        bills = (offer or {}).get('billing') or []
        b = next((x for x in bills if x.get('kind') == payload.get('billing')), bills[0] if bills else {})
        page = b.get('key_page') or (offer or {}).get('key_page')
    if not isinstance(page, str) or not page.startswith('https://'):
        raise ValueError('找不到这一家的网站。')
    return page


def own_key(payload):
    """用户在引导里同意用这个程序自己设置里配的 API Key：交核心记进允许的线路。Key 本身不经过这里。"""
    prog = payload.get('program')
    if prog not in HARNESS_PROGRAMS:   # 装好、自己配好了的程序（OpenCode、DeepSeek Harness）它问的那一个模型
        raise ValueError('这个程序没有自己配的 API Key。')
    model = payload.get('model')
    if model is not None and not isinstance(model, str):
        raise ValueError('这个程序没有自己配的 API Key。')
    return engine().allow_own(prog, **({'model': model} if model else {}))   # 页面上写着的那个模型：核心核对，换了就不记


def custom(payload):
    """新界面「其他」：接口地址、API Key、模型名交核心试一次、试通了存（tools/onboard.py 的 save_custom）。Key 只经标准输入进来，不回给页面。"""
    url_, secret, model = payload.get('base_url'), payload.get('key'), payload.get('model') or ''
    if not isinstance(url_, str) or not url_.strip() or not isinstance(secret, str) or not secret.strip() or not isinstance(model, str):
        raise ValueError('先把接口地址和 API Key 填上。')
    if 'opencode' in quick():   # 页面上认得的那一份；没点头、电脑上另有他自己装的，页面还没说过要用它，照没装算（核心回 no-program，页面带他装或者找）
        keep_ours('opencode')
        got = engine().save_custom(url_, secret, model)
    else:
        from tools.onboard import SAY
        got = dict(ok=False, code='no-program', why=SAY['no-program'].format(title='OpenCode'), models=[])
    return {k: got.get(k) for k in ('ok', 'code', 'why', 'models', 'route', 'name', 'model', 'usable') if k in got}


def remember(payload):
    """用户自己指了程序在哪（主进程的选文件窗口给的路径，页面传不进来）：名字对得上、起得来才记住（program_finder.remember），以后先用它。"""
    from shell import program_finder
    pid, path = payload.get('program'), payload.get('path')
    if not isinstance(pid, str) or (pid not in programs.PROGRAMS and pid not in program_finder.TOOLS and pid not in program_finder.acp_ids()) or not isinstance(path, str):
        raise ValueError('没有这个程序。')
    got = program_finder.remember(pid, path)
    program_finder.forget_cache()
    return got


def where(payload):
    """设置里看的「在哪找过」：上一遍认程序的记录，一个程序一行 {id, title, found, path, via, version, looked, failed:[{via, why}]}。"""
    from shell import program_finder
    rows = (program_finder.last_record().get('programs') or {})
    out = []
    for pid, v in rows.items():
        if not isinstance(v, dict):
            continue
        out.append(dict(id=pid, title=v.get('title') or pid, found=bool(v.get('path')), path=v.get('path'), via=v.get('via'), version=v.get('version'),
                        looked=[x for x in v.get('looked') or [] if x in program_finder.SOURCES],
                        failed=[dict(via=f.get('via'), why=f.get('why')) for f in v.get('failed') or [] if isinstance(f, dict)],
                        pickable=True))
    return dict(programs=out, sources=list(program_finder.SOURCES))


def probe(payload):
    """「当场试一下」：已装的程序现在能不能用、差哪一步，只用不花钱的办法。program 不给时是这台电脑上找得到的全部。
    窗口这一半起程序问版本和登录（look），核心那一半看存的 Key、自家登录（tools/onboard.py 的 probe）。
    回 {programs: [{program, title, installed, version, state, ready, why, fix}]}；state 和 fix 的取值见 tools/onboard.py 的 probe，这里多两种：
    missing（没找到，fix install 或 pick）、broken（找到了起不来，fix pick）。"""
    from concurrent.futures import ThreadPoolExecutor
    pid = payload.get('program')
    if pid is not None and pid not in programs.PROGRAMS:
        raise ValueError('没有这个程序。')
    pids, ask = ([pid], [pid]) if pid else visible()   # 没点头：只试页面上看得见的，问登录的只有直接用它自己登录的那几家
    core = engine()

    def one(p):
        head = dict(program=p, title=programs.PROGRAMS[p]['title'])
        have = programs.look(p) if p in ask else programs.seen_only(p)
        if have is None:
            return dict(head, installed=False, version=None, state='missing', ready=False, fix=dict(kind='install' if p in INSTALLABLE else 'pick', program=p))
        if have.get('version') is None and have.get('failed'):
            return dict(head, installed=True, version=None, state='broken', ready=False, fix=dict(kind='pick', program=p))
        try:
            if p not in ask:   # 只查存的 Key 能不能用，不问他自己的登录
                verdict = core.key_verdict(core.store(), p) or dict(state='unknown', ready=False)
            else:
                verdict = core.probe(p, have.get('signedIn'), have.get('how'), have.get('problem')) if hasattr(core, 'probe') else dict(state='unknown', ready=False)
        except Exception:   # noqa: BLE001  查不出来照实说，不把程序原文交给页面
            verdict = dict(state='unknown', ready=False, fix=dict(kind='retry'))
        verdict = {k: v for k, v in verdict.items() if k in ('state', 'ready', 'why', 'fix', 'resets_at')}
        if not re.search(r'[一-鿿]', str(verdict.get('why') or '')) and verdict.get('why') not in ('slow', 'failed', 'format', 'free-models', 'own-config'):
            verdict['why'] = ''
        return dict(head, installed=True, version=have.get('version'), **verdict)
    with ThreadPoolExecutor(max(1, min(8, len(pids)))) as pool:
        rows = list(pool.map(one, pids))
    return dict(programs=rows)


def try_free(payload):
    """「当场试一下」OpenCode 自带的免费模型（不花钱）：交核心的 try_free。核心还没有这一项时照实说。"""
    core = engine()
    model = payload.get('model')
    if model is not None and not (isinstance(model, str) and 0 < len(model) <= 120):
        raise ValueError('没有这个模型。')
    if not hasattr(core, 'try_free'):
        raise ValueError('这个版本还不能当场试免费模型。')
    return core.try_free(model)


WRITES = ('home-key', 'look', 'apply', 'remember', 'own-key', 'scan', 'find', 'probe')   # 会写核心用户目录里只有用户能改的文件的请求：主进程起它们时带窗口的钥匙（onboard-ipc.cjs）


def handle(request):
    op, payload = request.get('op'), request.get('payload') or {}
    if op not in OPS or not isinstance(payload, dict):
        raise TypeError
    if op in WRITES:   # 程序位置.json、找程序记录.json、允许的线路.json、默认项目.json：写之前留窗口的回执，成员干活时一轮结束也不被改回
        hand_key()
    if op == 'home-key':
        keep_ours('dsh')
        return engine().home_key(payload.get('key'))
    return dict(look=look, scan=scan, find=find, key=key, check=check, apply=apply, url=url, remember=remember, where=where, probe=probe, custom=custom,
                **{'own-key': own_key, 'try-free': try_free})[op](payload)


def login(pid):
    """在后台起这个程序的网页登录：把它打印的登录网址交给主进程去开，等它自己结束，再认一次登没登好。"""
    say = lambda **e: (sys.stdout.write(json.dumps(e, ensure_ascii=False) + '\n'), sys.stdout.flush())  # noqa: E731
    if pid not in LOGIN:
        say(done=True, signedIn=False)
        return 2
    path = programs.locate(pid)
    argv = programs.argv_of(path) if path else None
    if not argv:
        say(done=True, signedIn=False)
        return 1
    try:
        from core.bases.base import spawn, kill_tree
    except ImportError:
        spawn = lambda a, **kw: subprocess.Popen(a, **kw)  # noqa: E731
        kill_tree = lambda p: p.kill()  # noqa: E731
    try:
        proc = spawn([*argv, *LOGIN[pid][0]], stdin=subprocess.DEVNULL, stdout=subprocess.PIPE, stderr=subprocess.STDOUT,
                     creationflags=programs.HIDE, cwd=os.environ.get('TEMP') or None, **(dict(env=programs.beside(dict(os.environ), argv[0])) if programs.POSIX else {}))
    except OSError:
        say(done=True, signedIn=False)
        return 1
    timer = threading.Timer(LOGIN_WAIT, lambda: kill_tree(proc))
    timer.daemon = True
    timer.start()
    sent = False
    allowed = LOGIN[pid][1]
    for raw in proc.stdout:
        line = raw.decode('utf-8', 'replace')
        if sent:
            continue
        for found in re.findall(r'https://[^\s"\'<>]+', line):
            host = re.match(r'https://([^/:?#]+)', found)[1].lower()
            if any(host == d or host.endswith('.' + d) for d in allowed):
                say(url=found.rstrip('.,;)'), opened=LOGIN[pid][2])
                sent = True
                break
    proc.wait()
    timer.cancel()
    have = programs.look(pid)
    say(done=True, signedIn=bool(have and have.get('signedIn') is True))
    return 0


def owner_only():
    """成员的进程不能替用户接程序、记程序位置、同意按量 Key（照 tools/acp_seats.py 的 owner_only）：
    带着 CREATOR_SEAT、CREATOR_KIT_TOKEN 这些的一律不办。只有窗口（主进程 onboard-ipc.cjs）起的才办。"""
    from tools.acp_seats import owner_only as refuse
    refuse()


def main(argv=None):
    argv = sys.argv[1:] if argv is None else argv
    sys.stdout.reconfigure(encoding='utf-8')
    try:
        owner_only()
    except PermissionError as error:
        if argv[:1] == ['login']:
            sys.stdout.write(json.dumps(dict(done=True, signedIn=False), ensure_ascii=False) + '\n')
        else:
            print(json.dumps(dict(ok=False, error=str(error)), ensure_ascii=False))
        return 0
    if argv[:1] == ['login'] and len(argv) == 2:
        return login(argv[1])
    try:
        request = json.loads(sys.stdin.buffer.read(64 * 1024).decode('utf-8'))
        if not isinstance(request, dict):
            raise TypeError
        result = dict(ok=True, value=handle(request))
    except (TypeError, KeyError, RecursionError, json.JSONDecodeError, UnicodeError):
        result = dict(ok=False, error=FAIL)
    except OSError:
        result = dict(ok=False, error='没记下来，再试一次。' if request.get('op') == 'look' else FAIL)
    except ValueError as error:   # 核心和这里都只把给人看的话放进 ValueError
        text = str(error)
        result = dict(ok=False, error=text if re.search(r'[一-鿿]', text) else FAIL)
    except Exception:   # noqa: BLE001  别的不把程序原文交给页面
        result = dict(ok=False, error=FAIL)
    print(json.dumps(result, ensure_ascii=False))
    return 0


if __name__ == '__main__':
    try:
        from shell.process_support import contain_process
        contain_process()   # 这个进程被结束时（主进程等太久结束它），它起的程序查询、登录一起结束，不留下
    except Exception:   # noqa: BLE001
        pass
    sys.exit(main())
