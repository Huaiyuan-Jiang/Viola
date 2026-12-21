"""Install one recommended skill from its official source, pinned and checked, only where the user agreed.

Nothing here writes before every file has been downloaded and matched against the list shipped with the software.
"""
from concurrent.futures import ThreadPoolExecutor
import hashlib
import json
import os
from pathlib import Path, PureWindowsPath
import re
import shutil
import stat
import time
import urllib.error
import urllib.parse
import urllib.request
import uuid

from plugins.skills import main as catalog

RAW_BASE = 'https://raw.githubusercontent.com'
RETRIES = 3
LIMITS = dict(file=40_000_000, total=120_000_000, count=2000)
SLUG = re.compile(r'[a-z0-9][a-z0-9-]*')
REPO = re.compile(r'[A-Za-z0-9][A-Za-z0-9._-]*/[A-Za-z0-9][A-Za-z0-9._-]*')
COMMIT = re.compile(r'[0-9a-f]{40}')
HEX = re.compile(r'[0-9a-f]{64}')

PROGRAMS = {
    'claude-code': 'Claude Code', 'codex': 'Codex', 'gemini-cli': 'Gemini CLI',
    'opencode': 'OpenCode', 'antigravity': 'Antigravity', 'dsh': 'DeepSeek Harness',
}
AGENTS_READERS = [PROGRAMS[name] for name in ('codex', 'gemini-cli', 'antigravity', 'dsh', 'opencode')]
# key -> (where, folder under the project or home, programs that read it)
TARGETS = {
    'project-claude': ('project', '.claude/skills', ['claude-code']),
    'project-agents': ('project', '.agents/skills', ['codex', 'gemini-cli', 'antigravity', 'dsh', 'opencode']),
    'global-claude-code': ('home', '.claude/skills', ['claude-code']),
    'global-agents': ('home', '.agents/skills', ['codex', 'gemini-cli', 'dsh', 'opencode']),
    'global-gemini-cli': ('home', '.gemini/skills', ['gemini-cli']),
    'global-opencode': ('home', '.config/opencode/skills', ['opencode']),
    'global-antigravity': ('home', '.gemini/config/skills', ['antigravity']),
    'global-dsh': ('home', '.dsh/skills', ['dsh']),
}
RECORD = '已装技能.json'
BLOCKED = ('foreign', 'modified', 'elsewhere')


def tree_hash(entries):
    digest = hashlib.sha256()
    for entry in sorted(entries, key=lambda item: item['path']):
        digest.update(f"{entry['path']}\0{entry['size']}\0{entry['sha256']}\n".encode('utf-8'))
    return digest.hexdigest()


def clean_relative(path):
    windows = PureWindowsPath(path)
    parts = path.split('/')
    if (not isinstance(path, str) or not path or windows.anchor or ':' in path or '\\' in path
            or any(part in ('', '.', '..') or part.endswith(('.', ' ')) for part in parts)):
        raise catalog.Problem('这份技能的文件清单里有不安全的路径，已拒绝。')
    return path


def check_entry(skill):
    """Refuse a list entry that is malformed before anything is downloaded."""
    try:
        source, files = skill['source'], skill['files']
        if (not SLUG.fullmatch(skill['id']) or not REPO.fullmatch(source['repo']) or not COMMIT.fullmatch(source['commit'])
                or not isinstance(files, list) or not 0 < len(files) <= LIMITS['count']
                or not HEX.fullmatch(skill['tree_sha256'])):
            raise catalog.Problem('这份技能在推荐列表里的记录不完整，已拒绝安装。')
        if source['path'] not in ('', '.'):
            clean_relative(source['path'])
        seen = set()
        for entry in files:
            clean_relative(entry['path'])
            if (entry['path'].casefold() in seen or not isinstance(entry['size'], int) or isinstance(entry['size'], bool)
                    or not 0 <= entry['size'] <= LIMITS['file'] or not HEX.fullmatch(entry['sha256'])):
                raise catalog.Problem('这份技能的文件清单有重复或不合格的条目，已拒绝。')
            seen.add(entry['path'].casefold())
        if 'SKILL.md' not in {entry['path'] for entry in files}:
            raise catalog.Problem('这份技能的文件清单里没有 SKILL.md，已拒绝。')
        if sum(entry['size'] for entry in files) > LIMITS['total']:
            raise catalog.Problem('这份技能太大，已拒绝。')
        if tree_hash(files) != skill['tree_sha256']:
            raise catalog.Problem('这份技能的文件清单和它的总指纹对不上，已拒绝安装。')
    except (KeyError, TypeError):
        raise catalog.Problem('这份技能在推荐列表里的记录不完整，已拒绝安装。') from None
    return skill


class NoRedirect(urllib.request.HTTPRedirectHandler):
    def redirect_request(self, *args, **kwargs):
        return None


def source_url(skill, relative):
    source = skill['source']
    base = os.environ.get('CREATOR_SKILLS_RAW_BASE') or RAW_BASE
    quoted = '/'.join(urllib.parse.quote(part) for part in [*source['path'].split('/'), *relative.split('/')] if part not in ('', '.'))
    return f"{base.rstrip('/')}/{source['repo']}/{source['commit']}/{quoted}"


def download(url, size):
    """Fetch one file from the official source. Redirects are not followed, so the bytes come from the address we meant."""
    try:
        parts = urllib.parse.urlsplit(url)
        encrypted = parts.scheme == 'https' or (parts.scheme == 'http' and parts.hostname == '127.0.0.1')
    except ValueError:
        encrypted = False
    if not encrypted:
        raise catalog.Problem('下载地址必须是加密连接。')
    opener = urllib.request.build_opener(NoRedirect)
    request = urllib.request.Request(url, headers={'User-Agent': 'viola-skill-install'})
    for attempt in range(RETRIES):
        try:
            with opener.open(request, timeout=60) as reply:
                return reply.read(size + 1)
        except urllib.error.HTTPError as error:
            if error.code < 500 and error.code != 429:
                raise catalog.Problem('官方来源上找不到固定版本里的这个文件，没有写入任何文件。') from None
        except Exception:
            pass
        time.sleep(0.2 * (attempt + 1))
    raise catalog.Problem('连不上官方来源，没有写入任何文件。检查网络后再试。')


def fetch_verified(skill, fetch=download):
    """Return {relative path: bytes}, every file matched to the list. Raise before returning if anything differs."""
    check_entry(skill)

    def one(entry):
        data = fetch(source_url(skill, entry['path']), entry['size'])
        if len(data) != entry['size'] or hashlib.sha256(data).hexdigest() != entry['sha256']:
            raise catalog.Problem(f"下载下来的 {entry['path']} 和软件记下的指纹对不上，已拒绝安装，没有写入任何文件。")
        return entry['path'], data

    with ThreadPoolExecutor(6) as pool:
        return dict(pool.map(one, skill['files']))


def home_dir(home=None):
    return Path(home) if home is not None else Path.home()


def is_link(path):
    """A symlink or a Windows directory junction. Both send reads and deletes somewhere else.

    Read from lstat, which does not follow the link: Path.is_junction only exists from Python 3.12 and the software accepts 3.11.
    """
    try:
        st = os.lstat(path)
    except (OSError, ValueError):
        return False
    if stat.S_ISLNK(st.st_mode):
        return True
    mount_point = getattr(stat, 'IO_REPARSE_TAG_MOUNT_POINT', 0xA0000003)
    return bool(getattr(st, 'st_file_attributes', 0) & 0x400) and getattr(st, 'st_reparse_tag', 0) == mount_point


def base_dir(key, folder, home=None):
    if key not in TARGETS:
        raise catalog.Problem('没有这个安装位置。')
    if TARGETS[key][0] == 'project':
        if not folder:
            raise catalog.Problem('先打开一个项目，才能装进项目。')
        return Path(folder)
    return home_dir(home)


def target_dir(key, folder, home=None):
    return base_dir(key, folder, home).joinpath(*TARGETS[key][1].split('/'))


def stays_inside(key, folder, home=None):
    """False when a folder on the way down (.agents, .claude, skills) is a link that leads out of the project or home."""
    try:
        return target_dir(key, folder, home).resolve().is_relative_to(base_dir(key, folder, home).resolve())
    except (OSError, RuntimeError):
        return False


def read_record(user):
    """{skill id: {'places': [...]}}. Every place carries its own file list and fingerprints: spots can hold different versions."""
    value = catalog.read_object(Path(user) / RECORD, missing=True)
    installed = value.get('installed', {})
    if not isinstance(installed, dict) or not all(isinstance(row, dict) for row in installed.values()):
        raise catalog.Problem(f'{RECORD} 格式有误。')
    record = {}
    for skill_id, row in installed.items():
        shared = {name: row[name] for name in ('commit', 'tree_sha256', 'files', 'digests') if name in row}  # 旧记录一条技能只存一份
        record[skill_id] = {'places': [{**shared, **place} for place in row.get('places', []) if isinstance(place, dict)]}
    return record


def places(record, skill_id):
    return record.get(skill_id, {}).get('places', [])


def find_place(record, skill_id, key, path):
    return next((item for item in places(record, skill_id)
                 if item.get('target') == key and Path(item.get('dir', '')) == path), None)


def files_under(path):
    """Every file, link and junction below path, as relative names. Links are listed, never followed."""
    found, pending = set(), [path]
    while pending:
        with os.scandir(pending.pop()) as entries:
            for entry in entries:
                item = Path(entry.path)
                if not is_link(item) and entry.is_dir(follow_symlinks=False):
                    pending.append(item)
                else:
                    found.add(item.relative_to(path).as_posix())
    return found


def plain_folders(path):
    """Real folders below path, deepest first. A link or junction is never entered, so nothing outside path is touched or walked."""
    found, pending = [], [path]
    while pending:
        with os.scandir(pending.pop()) as entries:
            for entry in entries:
                item = Path(entry.path)
                if not is_link(item) and entry.is_dir(follow_symlinks=False):
                    found.append(item)
                    pending.append(item)
    return sorted(found, key=lambda item: len(item.parts), reverse=True)


def intact(path, info):
    """True when exactly the files this software wrote are here, byte for byte."""
    try:
        if files_under(path) != set(info.get('files', [])):
            return False
        for relative, digest in (info.get('digests') or {}).items():
            if hashlib.sha256(path.joinpath(*relative.split('/')).read_bytes()).hexdigest() != digest:
                return False
    except OSError:
        return False
    return True


def place_state(skill, key, folder, record, home=None):
    """free | same | older | modified | foreign | elsewhere: what is already at this spot.

    foreign is something this software did not put there. modified is ours, but with files added or changed since.
    elsewhere means a folder above it is a link that leads outside the chosen project or home.
    """
    if not stays_inside(key, folder, home):
        return 'elsewhere'
    path = target_dir(key, folder, home) / skill['id']
    if not path.exists() and not is_link(path):
        return 'free'
    info = find_place(record, skill['id'], key, path)
    if info is None or is_link(path) or not path.is_dir():
        return 'foreign'
    if not intact(path, info):
        return 'modified'
    return 'same' if info.get('tree_sha256') == skill['tree_sha256'] else 'older'


def refuse(skill, key, folder, state, home=None):
    destination = target_dir(key, folder, home) / skill['id']
    if state == 'elsewhere':
        raise catalog.Problem(f'{destination.parent} 的上层有一个指向别处的链接，文件会写到你没有选的地方，没有安装。')
    raise catalog.Problem(f'{destination} 这里已经有一个同名的技能，不是本软件原样装的，没有动它。要换的话请先自己处理掉。')


def write_tree(destination, files):
    """Write into a sibling folder first, so a failure never leaves half a skill behind."""
    parent = destination.parent
    parent.mkdir(parents=True, exist_ok=True)
    stage = parent / f'{RESIDUE_PREFIX}installing-{destination.name}-{uuid.uuid4().hex[:8]}'
    try:
        for relative, data in files.items():
            path = stage.joinpath(*relative.split('/'))
            if not path.resolve().is_relative_to(stage.resolve()):
                raise catalog.Problem('文件路径越界，已拒绝。')
            path.parent.mkdir(parents=True, exist_ok=True)
            path.write_bytes(data)
        return stage
    except BaseException:
        shutil.rmtree(stage, ignore_errors=True)
        raise


# What an interrupted install can leave next to a skill. Agents scan folders by SKILL.md, so these must not linger.
# Only names that start with this software's own prefix count. A hidden folder the user named by hand is never ours,
# and leftovers named the old way (.name.old-xxxxxxxx) cannot be told from a user's backup, so they are left alone.
RESIDUE_PREFIX = '.viola-skill-'
RESIDUE = re.compile(re.escape(RESIDUE_PREFIX) + r'(?:installing|old)-[a-z0-9][a-z0-9-]*-[0-9a-f]{8}')


def sweep(parent, older_than=0):
    """Delete leftovers of an interrupted install in one skills folder. Only names this software made, only real folders."""
    parent = Path(parent)
    try:
        if not parent.is_dir() or is_link(parent):
            return
        for item in parent.iterdir():
            if (RESIDUE.fullmatch(item.name) and not is_link(item) and item.is_dir()
                    and time.time() - item.stat().st_mtime >= older_than):
                shutil.rmtree(item, ignore_errors=True)
    except OSError:
        pass


def undo(steps):
    """Put every spot back the way it was before the install began. Returns the spots that could not be restored."""
    broken = []
    for step in reversed(steps):
        try:
            if step['placed']:
                shutil.rmtree(step['destination'])
            if step['backup'] is not None:
                os.replace(step['backup'], step['destination'])
        except OSError:
            broken.append(step['destination'])
    return broken


def install(skill, keys, folder, user, fetch=download, home=None, lock=None, save=None):
    """Download, verify, then write to every chosen spot. Either all spots are changed or every spot is left as it was."""
    if not isinstance(keys, list) or not keys or len(set(keys)) != len(keys) or any(key not in TARGETS for key in keys):
        raise catalog.Problem('请先选好装到哪里。')
    check_entry(skill)
    record = read_record(user)
    for key in keys:
        state = place_state(skill, key, folder, record, home)
        if state in BLOCKED:
            refuse(skill, key, folder, state, home)
    files = fetch_verified(skill, fetch)
    stages, steps = [], []
    try:
        with lock(Path(user) / RECORD):
            record = read_record(user)
            states = {}
            for key in keys:
                states[key] = place_state(skill, key, folder, record, home)
                if states[key] in BLOCKED:
                    refuse(skill, key, folder, states[key], home)
                sweep(target_dir(key, folder, home))
            for key in keys:
                destination = target_dir(key, folder, home) / skill['id']
                try:
                    stages.append(write_tree(destination, files))
                except OSError:
                    raise catalog.Problem(f'写不进 {destination.parent}，没有改动任何东西。') from None
            done = []
            for key, stage in zip(keys, stages):
                destination = target_dir(key, folder, home) / skill['id']
                step = dict(destination=destination, backup=None, placed=False)
                if states[key] in ('same', 'older'):
                    step['backup'] = destination.with_name(f'{RESIDUE_PREFIX}old-{destination.name}-{uuid.uuid4().hex[:8]}')
                    os.replace(destination, step['backup'])
                steps.append(step)
                os.replace(stage, destination)
                step['placed'] = True
                done.append(dict(target=key, dir=str(destination), folder=str(folder) if TARGETS[key][0] == 'project' else None,
                                 commit=skill['source']['commit'], tree_sha256=skill['tree_sha256'],
                                 files=[entry['path'] for entry in skill['files']],
                                 digests={entry['path']: entry['sha256'] for entry in skill['files']}))
            kept = [item for item in places(record, skill['id']) if all(item.get('dir') != new['dir'] for new in done)]
            record[skill['id']] = {'places': [*kept, *done]}
            save(Path(user) / RECORD, {'version': 1, 'installed': record})
    except BaseException as error:
        for stage in stages:
            shutil.rmtree(stage, ignore_errors=True)
        broken = undo(steps)
        if broken:
            raise catalog.Problem('没装成功，而且这些位置没能恢复成原来的样子，请检查：' + '；'.join(str(path) for path in broken)) from None
        if isinstance(error, OSError):
            raise catalog.Problem('写入没做完，已经恢复成原来的样子，没有改动任何东西。') from None
        raise
    for step in steps:
        if step['backup'] is not None:
            shutil.rmtree(step['backup'], ignore_errors=True)
    return done


def remove(skill_id, key, folder, user, home=None, lock=None, save=None):
    """Delete only the files this software wrote, and only while they are still exactly as written.

    Anything the user added or edited stays. Returns True when something was left behind.
    """
    with lock(Path(user) / RECORD):
        record = read_record(user)
        if key in TARGETS:
            path = target_dir(key, folder, home) / skill_id
            info = find_place(record, skill_id, key, path)
            inside = stays_inside(key, folder, home)
        else:
            info = next((item for item in places(record, skill_id) if item.get('target') == key
                         and item.get('folder') in (None, str(folder) if folder else None)), None)
            path = Path(info['dir']) if info and info.get('dir') else None
            root_base = Path(folder) if info and info.get('folder') else home_dir(home)
            try:
                inside = (path is not None and path.name == skill_id and not is_link(path)
                          and path.resolve().is_relative_to(root_base.resolve()))
            except (OSError, RuntimeError):
                inside = False
        if info is not None and info.get('folder') not in (None, str(folder) if folder else None):
            info = None
        if info is None or path is None or is_link(path) or not path.is_dir() or not inside:
            raise catalog.Problem('软件没有在这里装过它，不会去删。')
        real = path.resolve()
        left = False
        for relative in info.get('files', []):
            try:
                clean_relative(relative)
            except catalog.Problem:
                continue
            target = path.joinpath(*relative.split('/'))
            digest = (info.get('digests') or {}).get(relative)
            try:
                if not target.exists() and not is_link(target):
                    continue
                if (digest is None or is_link(target) or not target.is_file() or not target.parent.resolve().is_relative_to(real)
                        or hashlib.sha256(target.read_bytes()).hexdigest() != digest):
                    left = True
                    continue
                target.unlink()
            except OSError:
                left = True
        try:
            folders = plain_folders(path)
        except OSError:
            folders, left = [], True
        for folder_path in [*folders, path]:
            try:
                folder_path.rmdir()
            except OSError:
                left = True
        remaining = [item for item in places(record, skill_id) if item is not info]
        if remaining:
            record[skill_id] = {'places': remaining}
        else:
            record.pop(skill_id, None)
        save(Path(user) / RECORD, {'version': 1, 'installed': record})
    return left
