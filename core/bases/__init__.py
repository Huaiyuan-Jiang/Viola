"""The harnesses this app can sit on. Adding one means one file with a Base subclass and one line here; a program that speaks ACP needs
only a sheet (core/bases/acp.py, docs/接入新的AI.md).

Each harness's code is loaded the first time it is named, so a look that needs one of them (the quota of one seat) loads only that one."""
import importlib
import json
import os
import time
from collections.abc import Mapping
from concurrent.futures import ThreadPoolExecutor
from pathlib import Path

from .base import CANNOT, limits_snapshot as _file_limits, normalize_limits, programs_dir, user_dir

CLASSES = dict(dsh='Dsh', claude='Claude', codex='Codex', opencode='OpenCode', gemini='Gemini', antigravity='Antigravity', mcode='Mcode', codebuddy='CodeBuddy', fake='Fake')


class Registry(Mapping):
    """{name: Base subclass}, each imported when first asked for."""
    def __init__(self):
        self.loaded, self.factories, self.sources = {}, {}, []

    def register(self, name, factory):
        if name in CLASSES:
            raise ValueError(name)
        self.factories[name] = factory

    def provide(self, source):
        """source() gives {name: class} each time it is asked: harnesses that come and go without code (ACP sheets, core/bases/acp.py)."""
        self.sources.append(source)

    def more(self):
        return {k: v for source in self.sources for k, v in source().items() if k not in CLASSES and k not in self.factories}

    def __getitem__(self, name):
        if name in self.factories:
            return self.factories[name]
        if name not in CLASSES and name in (more := self.more()):
            return more[name]
        cls = CLASSES[name]
        if name not in self.loaded:
            self.loaded[name] = getattr(importlib.import_module(f'.{name}', __name__), cls)
        return self.loaded[name]

    def __iter__(self):
        return iter((*CLASSES, *self.factories, *self.more()))

    def __len__(self):
        return len(CLASSES) + len(self.factories) + len(self.more())


ALL = Registry()
FITS = (('claude', 'sonnet', True), ('codex', None, True), ('antigravity', None, True), ('gemini', 'auto', None))   # subscriptions that see pictures, and what usable() says when logged in: the first this user is logged in to takes the team that comes with the software; Gemini CLI last, it is only found by a login record and Google no longer lets personal accounts use it
profile_for = lambda model: ""
capabilities = lambda base, model: {}
own_routes = lambda: []   # [(harness, model, name)] of the user's own subscriptions ready to run here, set at start (tools/runtime_boot.py)
domestic = lambda base, model: None   # True: a model made in China (the user's domestic models), False: one from abroad, None: not known; set at start (tools/runtime_boot.py)


def hears(base, model):
    caps = capabilities(base, model) or {}   # a route that does not resolve now says nothing 
    return base in ALL and (ALL[base].hears or bool(caps.get("audio") and caps.get("video")))


def shown(base, model):
    """A member's model as the windows show it: the placeholder an Antigravity member was once given, and its Neon with the level in the name, read
    as the model on the list."""
    from . import antigravity
    return antigravity.NEON if base == 'antigravity' and antigravity.named(model)[0] == antigravity.NEON else model


def level_in(base, model):   # the thinking level an older project keeps in an Antigravity model's name, '' for none
    from . import antigravity
    return antigravity.named(model)[1] if base == 'antigravity' else ''


def __getattr__(attr):   # bases.Claude and the like, as before, loaded when named
    found = next((name for name, cls in CLASSES.items() if cls == attr), None)
    if found is None:
        raise AttributeError(attr)
    return ALL[found]


def get(name):
    return ALL[name]()


def may_follow(name, other):
    """May the software by itself put a read-only seat of harness `name` on `other`: never one held to reading on one that is not, nor any on one that
    cannot work read-only at all (Base.holds_read_only)."""
    now, then = (getattr(ALL.get(n), 'holds_read_only', None) for n in (name, other))
    return then is True or then is None and not now


def limits_snapshot(name):
    """Generic quota/limits snapshot for harness `name` ({resetsAt, resetsText, ...} or {}), never contacting a model."""
    if name in ALL:
        inst = get(name)
        info = inst.quota_info()
        if info:
            return normalize_limits(info)
        last = getattr(inst, 'last_limits', None)
        if callable(last):
            try:
                return normalize_limits(last())
            except Exception:
                return {}
    return _file_limits(name)


QUIET = '还没查过电脑上有没有装这家。想用的话，去设置的「AI 服务」里打开「查找电脑上装好的 AI」。'   # consent.py
NOT_YET = '还没接上任何 AI，先去设置的「AI 服务」里接一家，接好就能开始。'
SEEN, SEEN_S = 'bases_seen.json', 600   # the list last asked for, in the user's folder: the window's first look takes it at once


# How the rest set a thinking level, where it is no flag the software hands over (each harness's own help and settings): Gemini CLI reads it
# only from its own settings. Every other: 'none'.
EFFORT_HOW = dict(gemini='own_settings')


def effort_of(base, model):
    """What the window shows for a seat's thinking level: {thinks: False} for a model known to have no thinking, else {thinking_by} (Base.thinking_by),
    with {efforts, effort_now} where it can be set; {} where that cannot be read."""
    try:
        if base.thinks(model) is False:
            return dict(thinks=False)
        levels = base.efforts(model) or []
        return dict(thinking_by=base.thinking_by(model), **({'efforts': levels} if levels else {}), **({'effort_now': now} if levels and (now := base.effort_now(model)) else {}))
    except Exception:   # noqa: BLE001  a route or catalog that cannot be read now: the level is not offered, the list still comes
        return {}


def mine(base):   # the program this harness runs is one the software put in (programs_dir): asked even when the user said not to look at theirs
    try:
        exe = base.exe()
        parts = [Path(p) for p in (exe if isinstance(exe, list) else [exe]) if p and Path(p).is_absolute()]
        return bool(parts) and parts[-1].resolve().is_relative_to(Path(programs_dir()).resolve())   # [node, its script]: the script says whose it is
    except Exception:   # noqa: BLE001  no exe() (an ACP sheet's) or none to be found: not the software's
        return False


def here(listed, folder):   # the list as it is for the project in `folder` (Base.away)
    for b in listed if folder else []:
        if any(m.get('thinking_by') == 'us' for m in b['models']) and get(b['name']).away(folder):
            [m.update(thinking_by='program') for m in b['models'] if m.get('thinking_by') == 'us']
    return listed


def catalog(fresh=True, folder=None):
    """What `bases --json` answers: each real harness, can it be used here, the models to pick from. A file named by CREATOR_BASES_FILE
    stands in for all of it (tests, screenshots of the window): nothing is started and no harness's settings are read then.
    Every harness is asked at once, not one after another (the window's 加成员 list was slow, slower still from
    cold, while each program was started in turn). fresh=False takes the list asked for within SEEN_S seconds if there is one: the window
    shows that and asks again fresh behind it."""
    if os.environ.get('CREATOR_BASES_FILE'):
        with open(os.environ['CREATOR_BASES_FILE'], encoding='utf-8') as given:
            return json.load(given)
    names, seen = [n for n in ALL if n != 'fake'], user_dir() / SEEN
    from . import consent
    quiet, may = not consent.answer(), consent.may_start()   # no yes from the user: only what is connected and the software's own are asked
    saved = quiet and consent.settled()   # something of theirs is saved here: the window never says that no AI is connected
    if not fresh and not quiet:
        try:
            kept = json.loads(seen.read_text(encoding='utf-8'))
            if isinstance(kept, list) and [b.get('name') if isinstance(b, dict) else None for b in kept] == names and \
                    all(0 <= time.time() - (b.get('checked_at') or 0) < SEEN_S for b in kept):
                return here(kept, folder)
        except (OSError, ValueError, TypeError):
            pass

    def one(name):
        base = get(name)
        seen = may(name)
        (usable, why), models = (base.usable(), base.models()) if seen else ((None, QUIET), [])
        for model in models or []:
            if caps := capabilities(name, model["id"]):
                model["caps"] = caps
            model.update(effort_of(base, model["id"]))
        return dict(name=name, title=base.title, usable=usable, why=why, fix='' if usable else base.fix, models=models or [],
                    free_model=models is None, **(effort_of(base, '') if models is None else {}), streams=base.streams, steers=base.steers, hears=base.hears, mcp=base.mcp, notes=base.conditions() if seen else [], checked_at=int(time.time()),
                    effort_how=base.effort_how if base.effort_how != 'none' else EFFORT_HOW.get(name, 'none'), **({} if seen else {'unseen': 'saved' if saved else True}))
    with ThreadPoolExecutor(max(len(names), 1)) as pool:
        out = list(pool.map(one, names))
    if quiet:
        return here(out, folder)   # not kept: once the user lets it look, the next first look asks them all
    try:
        seen.parent.mkdir(parents=True, exist_ok=True)
        (tmp := seen.with_name(f'{SEEN}.{os.getpid()}.tmp')).write_text(json.dumps(out, ensure_ascii=False), encoding='utf-8')
        os.replace(tmp, seen)
    except OSError:
        pass   # only the next first look is slower
    return here(out, folder)
