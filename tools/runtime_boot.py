"""Assemble the drivers and model hints for the desktop and Headless entry points."""
from pathlib import Path

from core import bases

from tools.routes_loader import model_info, profile_for

MEMORY = Path(__file__).resolve().parents[1] / 'shell' / 'studio_memory.py'   # optional client memory in shell/studio_memory.py; may not be there
ROUTED = ('claude_route', 'dsh_key', 'opencode_key', 'mcode_key', 'codebuddy_key')   # drivers on a key the user gave the software


def capabilities(base, model):
    """What a model takes, as a dict; {} when that is not known (a route that does not resolve right now, a model with no profile)."""
    if base == 'gemini':
        return dict(text=True, image=True, audio=True, video=True, tools=True)
    if base in ROUTED:   # a route's model: what its preset declares
        return bases.get(base).model_capabilities(model) or {}
    return model_info(model)['caps'] or {}


def domestic(base, model):
    """Whether a seat's model is made in China, by its family's region in presets/model_families.json (a route's model by its name too):
    True, False, or None when the family is not known."""
    region = model_info(model).get('region')
    return True if region == '国内' else False if region == '国外' else None


BASE_OF = dict(claude_route='claude_route', opencode='opencode_key', dsh='dsh_key', mcode='mcode_key', codebuddy='codebuddy_key')


def own_routes():
    """The user's own subscriptions ready to run on this computer: [(harness, model, name)], the settings page's first."""
    try:
        from shell.routes_store import RouteStore
        rows = RouteStore().list()
    except (OSError, ValueError, ImportError):
        return []
    return [(BASE_OF[r['harness']], r['selector'], r['name']) for r in rows if r['harness'] in BASE_OF and not r['blocked'] and r['has_key'] and r['enabled']]


def routed():
    """(the harnesses of the lines on a key the user gave the software and left on, is any line saved here at all): whether each can run now is not asked."""
    try:
        from shell.routes_store import RouteStore
        store = RouteStore()
        rows = store.saved()
    except (OSError, ValueError, ImportError):
        return set(), True   # a store that cannot be read: something is there
    return {BASE_OF[r['harness']] for r in rows if r['harness'] in BASE_OF and r['has_key'] and r['enabled']}, not store.empty()


def looks():
    """core/bases/consent.py with all it reads by in place: what the desk saves (core.desk.project) and the lines of the settings page."""
    from core.bases import consent
    from core.desk import project   # noqa: F401
    consent.routed = routed
    return consent


def served(plugins):
    """The material plugin's MiniMax transcription is there and the MiniMax plan key it uses was kept in the first-run guide, or its DeepSeek
    transcription is there and the DeepSeek key was kept."""
    for vendor, config in (('minimax', 'minimax_asr.json'), ('deepseek', 'deepseek_asr.json')):
        if not (Path(plugins) / 'material' / config).is_file():
            continue
        try:
            from tools import onboard, transcribe_key
            preset, start = transcribe_key.PLAN[vendor]
            if (onboard.kept_key(onboard.store(), preset) or '').startswith(start):
                return True
        except (OSError, ValueError):   # a vault that cannot be read is no service
            continue
    return False


def install():
    from core.desk import job
    from tools.key_routes import ROUTED as KEYED
    from tools.routes_runtime import ClaudeRoute

    from core.for_model import kit
    from tools import footage_helper
    kit.SERVICES['reel'] = {'story_ready': footage_helper.ready}
    job.served = served

    for driver in (ClaudeRoute, *KEYED):
        bases.ALL.register(driver.name, driver)
    bases.profile_for, bases.capabilities, bases.domestic = profile_for, capabilities, domestic
    bases.own_routes = own_routes
    from core.for_model import kit
    kit.SERVICES.setdefault('usage', {})['may'] = looks().may_read   # a member asking for quotas is told no more than the quota page
    from tools import acp_seats
    acp_seats.install()   # programs that speak ACP, from the sheets (core/bases/acp.py), able to read their keys and the user's confirmation
    from tools import seat_job
    seat_job.install()   # what a member's harness starts can tell it is under a member (tools/seat_job.py)
    from tools import prefs_folder
    prefs_folder.install()   # the user's own preference folder, after the software's own rules (tools/prefs_folder.py)
    from tools import old_checks
    old_checks.install()   # the software's own checks kept from before an update never hold a project (tools/old_checks.py)
    from tools import memory_line
    memory_line.install()   # what the user confirmed to remember, the card after a finished video (tools/memory_line.py)
    from core.desk import project
    from tools import workflow_hints
    workflow_hints.install()
    if (memory := client_memory()) and not any(getattr(f, 'client_memory', False) for f in project.USER_RULES):
        project.USER_RULES.append(memory)
    if memory_line.scoped_rules not in project.USER_RULES:
        project.USER_RULES.append(memory_line.scoped_rules)


def client_memory():
    """The optional client memory: rules(home, info) of shell/studio_memory.py, what the user confirmed for this project's client,
    read from the user's folder and put after the user's own rules (core.desk.project.USER_RULES; core never imports shell).
    None when that file is not there, so nothing changes; one there that will not load is told to the member like any preference
    not read this time, and the work still starts."""
    if not MEMORY.is_file():
        return None
    try:
        from shell import studio_memory
        read = studio_memory.rules
    except Exception as broke:
        error = broke
    else:
        def remembered(home, info):
            return read(home, info)
        remembered.client_memory = True
        return remembered

    def remembered(home, info):
        raise error
    remembered.client_memory = True
    return remembered


def run_installed():
    """core.__main__ 命令行入口加上它自己 `python -m core` 时就有的那一层（已经 install 过的进程用，比如窗口的常驻读状态进程）：
    项目设置文件坏了这类核心用人话说的话（project.No）照样打成一行 JSON、退出 1，不打调用栈（窗口桥接靠这一句告诉用户）。"""
    from core.__main__ import main, show
    from core.desk import project

    try:
        main()
    except project.No as no:
        show(no.out)
        raise SystemExit(1) from None


if __name__ == '__main__':
    install()
    run_installed()
