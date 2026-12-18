"""读用户偏好文件夹里的两样东西（只读）：发布账号.json（每个账号的登录资料放在哪），不用问.md（哪些对外发布不用再问）。"""
import json
import os
import re
from pathlib import Path

ACCOUNTS = '发布账号.json'
GRANT_FILES = ('不用问.md', '不用问的事.md')
DEPTH = 3
DENY = ('不能', '不要', '不许', '禁止', '不可', '不得', '不准', '先问', '除外', '暂不', '别发', '不发', '严禁', '暂停', '审核', '确认', '草稿', '手动',
        '勿', '停止', '未经', '等我', '先让', '先给我', '不行', '取消', '关闭', '撤', '别',
        # 带条件、范围、前提的话：软件认不出条件满没满足，认成「一直都可以」就比用户说的宽了，所以一律当作还要问
        '仅限', '只限', '只有', '只能', '除了', '除非', '之外', '但是', '但只', '但要', '但必', '前提', '必须', '需要', '须先', '须经', '得先', '条件', '才能',
        '如果', '要是', '若是', '只要', '假如', '倘若', '万一', '的话',   # 最常说的条件
        '看过', '先看', '看一眼', '看一下')
# 授权要正面说出来：只有「发布」和平台、账号名在一行不算，还得有下面这类明确放行的话。
ALLOW = ('不用问', '不用再问', '不必问', '不必再问', '可以直接发', '直接发布', '可以发布', '允许发布', '自动发布', '同意发布', '可以公开发布', '允许直接')
PER_DAY = re.compile(r'(?:每天|每日|一天|一日)\s*(?:最多|至多|不超过|上限)?\s*(\d+)\s*(?:条|个|次|期|支)')


def user_dir():
    """用户文件夹：软件开工时已经把位置放进环境变量 CREATOR_USER_DIR（插件和成员的命令都靠它找）；没有就没有偏好可读。"""
    raw = os.environ.get('CREATOR_USER_DIR', '').strip()
    return Path(raw) if raw else None


def prefs_folder():
    """用户的偏好文件夹：用户文件夹里的 偏好文件夹.json 指到哪就是哪；没指就是用户文件夹下的「创作者偏好」。和软件的偏好文件夹同一个算法。"""
    base = user_dir()
    if base is None:
        return None
    try:
        got = json.loads((base / '偏好文件夹.json').read_text(encoding='utf-8-sig'))
        folder = got.get('folder') if isinstance(got, dict) else None
        if isinstance(folder, str) and folder.strip() and Path(folder).is_absolute():
            return Path(folder)
    except (OSError, ValueError):
        pass
    return base / '创作者偏好'


def _link(path):
    """符号链接或 Windows 目录联接（Python 3.11 的 os.path 没有 isjunction，就看有没有「挂载点」这种重解析标记）。"""
    if os.path.islink(path):
        return True
    isjunction = getattr(os.path, 'isjunction', None)
    if isjunction:
        return isjunction(path)
    try:
        return getattr(os.lstat(path), 'st_reparse_tag', 0) == 0xA0000003
    except OSError:
        return False


def trusted(top):
    """偏好文件夹里的话能不能信（和软件里 tools/prefs_folder.trusted 同一个判法，插件只能用标准库所以在这里写一份）：文件夹本身和它上面
    各级都不是链接，指到它的设置文件也不是链接，也不在任何项目文件夹里面（项目里的 AI 写得到那里的「不用问.md」）。"""
    top, base = Path(top), user_dir()
    if _link(top) or any(_link(p) for p in top.parents if p != Path(p.anchor)):
        return False
    if base is not None and _link(base / '偏好文件夹.json'):
        return False
    return not any((p / '.creator').is_dir() for p in (top, *top.parents))


def find(top, names):
    found = []
    if top is None or not Path(top).is_dir():
        return found
    top = Path(top)
    for here, dirs, files in os.walk(top):
        depth = len(Path(here).relative_to(top).parts)
        dirs[:] = sorted(d for d in dirs if not d.startswith(('.', '$')) and depth < DEPTH and not _link(Path(here) / d))   # 不进链接
        found += [Path(here) / n for n in sorted(files) if n in names and not _link(Path(here) / n)]
    return found


def accounts(platform):
    """回 ({账号名: 设置}, 说明)。文件没有或读不出来时账号是空的，说明里写原因。"""
    folder = prefs_folder()
    if folder is None:
        return {}, '软件没有告诉插件用户文件夹在哪（环境变量 CREATOR_USER_DIR 没设），读不到偏好文件夹。'
    if not trusted(folder):
        return {}, f'偏好文件夹 {folder} 是一个链接，或者在项目文件夹里面，项目里的 AI 写得到它，里面的账号不认。'
    path = folder / ACCOUNTS
    if not path.is_file():
        return {}, f'用户的偏好文件夹里没有 {ACCOUNTS}（偏好文件夹现在指向 {folder}）。'
    try:
        data = json.loads(path.read_text(encoding='utf-8-sig'))
        rows = data.get(platform, {})
        assert isinstance(rows, dict) and all(isinstance(v, dict) for v in rows.values())
    except (OSError, ValueError, AssertionError, AttributeError):
        return {}, f'{ACCOUNTS} 读不出来，要写成 {{"douyin": {{"账号名": {{"资料文件夹": "…"}}}}}} 这样的 JSON。'
    return rows, '' if rows else f'{ACCOUNTS} 里没有写 {platform} 的账号。'


def grant(platform_aliases, account):
    """用户在「不用问.md」里有没有写明：这个平台、这个账号的发布不用问。
    规矩：某一行同时写了平台的名字、账号名、「发布」和「不用问、可以直接发布」这类明确放行的话，而且没有「不能、不发、严禁、审核、草稿」这类否定或要人把关的话，才算允许；
    那一行里写了「每天最多 N 条」就是每天的上限。回 dict(ok, line, per_day, file, why)。"""
    top = prefs_folder()
    if top is not None and not trusted(top):
        return dict(ok=False, why=f'偏好文件夹（{top}）是一个链接，或者在项目文件夹里面，项目里的 AI 写得到它，里面的「不用问.md」不认。', file='', line='', per_day=None)
    files = find(top, GRANT_FILES)
    if not files:
        where = prefs_folder()
        return dict(ok=False, why=f'用户的偏好文件夹（{where or "位置不明，软件没设 CREATOR_USER_DIR"}）里没有「不用问.md」，没有预先同意过任何对外发布。', file='', line='', per_day=None)
    for path in files:
        try:
            text = path.read_text(encoding='utf-8-sig')
        except (OSError, ValueError):
            continue
        for raw in text.splitlines():
            line = raw.strip().lstrip('-*+ \t')
            if not line or line.startswith('#'):
                continue
            low = line.lower()
            if (account in line and '发布' in line and any(a.lower() in low for a in platform_aliases) and any(a in line for a in ALLOW) and not any(d in line for d in DENY)):
                m = PER_DAY.search(line)
                return dict(ok=True, line=line, per_day=int(m.group(1)) if m else None, file=path.name, why='')
    return dict(ok=False, file=files[0].name, line='', per_day=None,
                why=f'「{files[0].name}」里没有写到「{platform_aliases[0]}」「{account}」的发布（一行里要同时写平台名、账号名和「发布」，且没有「不能、先问」这类话）。')
