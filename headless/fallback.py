"""Another AI for a seat whose own AI cannot go on: who is picked, in what order, and what the owner has let it spend.

Used by run_task when the AI a run was handed to is stopped by something saying it again will not mend (a quota that is far away,
a login gone, a fault that stays after every try). Nothing here starts a model or reads a key: it only reads which harnesses this
computer lists as usable now (engine.bases) and the owner's own file 备选AI.json in the user folder:

    {"order": ["codex", "antigravity:gemini-4-neon-high"],   # tried in this order; a name alone takes that harness's first model
     "never": false,                                          # true: the software never swaps the AI by itself
     "metered": false,                                        # true: a swap to a harness that may bill per use (an API key) is allowed
     "subscription": ["mcode"]}                               # harnesses the owner says are logged in with a plan, not an API key

Default order: harnesses that are not of the same family as the one that stopped (another quota pool) first, in the order the
computer lists them; subscription ones before metered ones. A harness counts as a subscription one only when it is known to be one
(SUBSCRIPTION below: they stop by themselves on an API key or a pay-per-use account), when the computer's own list says so
(`billing`), or when the owner wrote it under "subscription". Anything else may be reached with a key that bills per use (the list
cannot tell a plan login from a key before the first work), so it is never taken without `metered`: that is the owner's money, the
run then stops and says so. A file that is there but unreadable stops the swap and says so (never taken as no file).
"""
import json
import time

from . import words as W

FILE = '备选AI.json'
MAX_SWAPS = 3
SUBSCRIPTION = ('claude', 'codex', 'antigravity', 'gemini')   # each of these refuses an API key or a pay-per-use account by itself (core/bases/*.py)
PLAN_BILLING = ('subscription', 'plan')


def family(name):
    return str(name).split('_')[0]


def metered(name, info=None, declared=()):
    """True unless this harness is known to be reached with a plan login: a name in SUBSCRIPTION, a `billing` of subscription/plan in
    what the computer lists, or one the owner wrote under "subscription". A name ending in _key, claude_route and any harness not known
    are metered (they may bill per use), whatever else they say."""
    name = str(name)
    if name.endswith('_key') or name == 'claude_route':
        return True
    billing = str((info or {}).get('billing') or '').lower()
    if billing == 'metered':
        return True
    return not (name in SUBSCRIPTION or name in declared or billing in PLAN_BILLING)


def read_prefs(user_dir):
    """(prefs, problem). problem: why the owner's file cannot be used (then nothing is swapped)."""
    path = user_dir / FILE
    if not path.is_file():
        return dict(order=[], never=False, metered=False, subscription=[]), None
    try:
        data = json.loads(path.read_text(encoding='utf-8-sig'))
    except (OSError, ValueError, RecursionError) as error:   # 套几千层的也是读不出来，不是整个无头跑法崩掉
        return None, W.say('swap.file.unreadable', 路径=path)
    order = data.get('order', []) if isinstance(data, dict) else None
    if not isinstance(data, dict) or not isinstance(order, list) or not all(isinstance(x, str) for x in order):
        return None, W.say('swap.file.format', 路径=path)
    plan = data.get('subscription', [])
    if not isinstance(plan, list) or not all(isinstance(x, str) for x in plan):
        return None, W.say('swap.file.subscription', 路径=path)
    for key in ('never', 'metered'):
        if key in data and not isinstance(data[key], bool):
            return None, W.say('swap.file.bool', 路径=path, 键=key, 值=json.dumps(data[key], ensure_ascii=False)[:20])
    return dict(order=order, never=data.get('never') is True, metered=data.get('metered') is True, subscription=plan), None


def pick(bases, current, prefs, tried=(), fits=lambda name: True):
    """([candidates in order of use], [(name, why not)]). A candidate is dict(base, model, title, metered). `bases`: engine.bases()['bases'].
    `fits`: may this seat go on with that harness (a read-only one not with every other)."""
    # usable: True (a login was found), None (installed; the login and the quota are only known at the first work: most of the domestic and every
    # metered one is so), False (not usable here). Only False is out; one surely usable is tried before one that is not sure.
    declared = tuple(prefs.get('subscription') or ())
    usable = {b['name']: b for b in bases or [] if b.get('usable') is not False and b['name'] != 'fake'}
    want, skipped = [], []
    for item in prefs['order']:
        name, _, model = item.partition(':')
        if name in usable:
            want.append((name, model or None))
        else:
            skipped.append((name, W.say('swap.skip.gone', 名称=name)))
    if not prefs['order']:
        want = [(n, None) for n in usable if family(n) != family(current)]
        want.sort(key=lambda x: (metered(x[0], usable[x[0]], declared), usable[x[0]].get('usable') is not True))
    out = []
    for name, model in want:
        if name == current and prefs['order']:   # listed, but the one that stopped: its quota and connection go with it (left out without a word)
            skipped.append((name, W.say('swap.skip.same', 名称=usable[name].get('title') or name)))
            continue
        if name in tried or name == current:
            continue
        info = usable[name]
        if not fits(name):
            skipped.append((name, W.say('swap.skip.readonly', 名称=info.get('title') or name)))
            continue
        costs = metered(name, info, declared)
        if costs and not prefs['metered']:
            skipped.append((name, W.say('swap.skip.cost', 名称=info.get('title') or name)))
            continue
        ids = [m['id'] for m in info.get('models') or [] if isinstance(m, dict) and m.get('id')]
        if model is None and not ids:
            skipped.append((name, W.say('swap.skip.nomodel', 名称=info.get('title') or name)))
            continue
        if model is not None and ids and model not in ids:
            skipped.append((name, W.say('swap.skip.badmodel', 名称=info.get('title') or name, 模型=model)))
            continue
        out.append(dict(base=name, model=model or ids[0], title=info.get('title') or name, metered=costs))
    return out, skipped


HANDOFF = ('上一位 AI（{old}）因为{why}停下了，现在换成你（{new}）接着做。先读项目里的记录和上一位做到哪了（项目记录、上一件活的交付、'
           '时间线、草稿区里留下的文件），已经做好的留着，从停下的地方接着做，不要从头重做。回话里用一句话告诉用户换过 AI，以及换的原因。')   # draft words for the model


def handoff_words(old, new, why):
    return HANDOFF.format(old=old, new=new, why=why)


def stamp():
    return time.strftime('%Y-%m-%d %H:%M:%S')
