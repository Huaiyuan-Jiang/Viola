"""The software's own checks that a project keeps from before an update run as the version shipped now, and never hold its work for the user.

A project keeps copies of the built-in checks (checks_templates). When its folder was renamed or moved, or it came from another computer, the
user's approvals (core/desk/rules.py) no longer name them, and every job stopped to ask the user to confirm the software's own code. A copy byte
for byte some version the software has shipped (VERSIONS) is known here by its content, and replaced in what a job takes along, in memory only:
nothing in the project or the approvals is written, so a file that cannot be replaced, or approvals another project's turn puts back, never leave
a project waiting for the user. What the user or anyone else changed is held as before.

Not in the core: install() puts it in, from tools/runtime_boot.py for every desk and command, and from shell/interface_bridge.py for the page that
lists the checks. Without it the core does as before: it asks."""
import hashlib
import re
import threading
from pathlib import Path

VERSIONS = '_各版本.txt'   # beside the templates: a line (listed) for every version of every one there has been, a retired one too
AS_READ = '读到的版本'   # in a taking whose built-in copies were brought up to date: the version of the files as they are in the folder


def listed(sha, rel):
    """The line of VERSIONS for one version of a template: its sha256, eight to a group (no run of digits long enough to read as somebody's number), and its name."""
    return '-'.join(re.findall('.{1,8}', str(sha))) + '  ' + rel


def ever(rules):
    """The lines of VERSIONS; none when it is not there or cannot be read."""
    try:
        return set((rules.TEMPLATES_DIR / VERSIONS).read_text(encoding='utf-8').splitlines())
    except (OSError, ValueError):
        return set()


def stood(rules, home, taken):
    """(what rules.unsure() says, the copies to bring up to date), both by one reading of the approvals. A copy that VERSIONS lists is the software's
    own, unless it was written over a version of the user's own (approved, none of the software's). When one of them is not what the approvals name,
    all are brought up to date together, but one no longer shipped that the user does stand behind runs on as it is. Approvals that cannot be read,
    or whose entry for this project is broken, let nothing old through."""
    path = rules.user_dir() / rules.APPROVED
    table = rules.events.peek(path, None)
    mine = table.get(str(Path(home).parent.resolve()), {}) if isinstance(table, dict) else None if path.exists() else {}
    versions = ever(rules) if isinstance(mine, dict) else set()
    mine = mine if isinstance(mine, dict) else {}
    named = {k: hashlib.sha256(data).hexdigest() for k, data in taken.items() if k.startswith('项目/')}
    known = {k for k, sha in named.items() if mine.get(k) == sha or (k not in mine and rules.shipped(k, taken[k]))}
    old = {k for k, sha in named.items() for source, rel in [rules._split(k)] if source == f'项目/{rules.WORKSHOP_DIR}' and listed(sha, rel) in versions
           and (k not in mine or listed(mine[k], rel) in versions)}
    gone = sorted(k + rules.GONE for k in mine if k.startswith((f'项目/{rules.FOLDER}/', f'项目/{rules.WORKSHOP_DIR}/')) and k not in taken)
    theirs = {k for k in old & known if not (rules.TEMPLATES_DIR / rules._split(k)[1]).is_file()}
    return [rules.LINKED] * (rules.LINKED in taken) + sorted(named.keys() - known - old) + gone, old - theirs if old - known else set()


def bring(rules, taken, old):
    """Those copies in the taking become the version shipped now; one no longer shipped is left out."""
    seen = rules.version(taken).encode()
    for k in old:
        try:
            taken[k] = (rules.TEMPLATES_DIR / rules._split(k)[1]).read_bytes()
        except FileNotFoundError:
            del taken[k]
        except OSError:   # held by another program just now: the software's earlier version, as the project has it
            pass
    taken[AS_READ] = seen


def install():
    """Into core.desk.rules, once: read() with the approvals judged brings the copies up to date in the same hold, unsure() never names one of the
    software's own, ours() knows the versions shipped before, version() stays that of the files in the folder (what the user looks at and confirms)."""
    from core.desk import rules
    if getattr(rules, 'old_checks_installed', False):
        return
    read, version, judging = rules.read, rules.version, threading.local()

    def read_now(home, judged=False):
        judging.on = judged
        try:
            return read(home, judged)
        finally:
            judging.on = False

    def unsure(home, taken):
        bad, old = stood(rules, home, taken)
        if old and getattr(judging, 'on', False):   # called by read(), inside its hold: `taken` is what the job gets
            bring(rules, taken, old)
        return bad

    def version_seen(taken):
        return taken[AS_READ].decode() if AS_READ in taken else version(taken)

    def ours(key, data):
        source, rel = rules._split(key)
        return rules.shipped(key, data) or data is not None and source == f'项目/{rules.WORKSHOP_DIR}' and listed(hashlib.sha256(data).hexdigest(), rel) in ever(rules)

    rules.read, rules.unsure, rules.version, rules.ours, rules.old_checks_installed = read_now, unsure, version_seen, ours, True
