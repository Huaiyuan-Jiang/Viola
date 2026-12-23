"""List and read the skills installed for the current project or on this computer, and the ways of working the software ships
(presets/做法/: one kind of job each, read only when that job comes), without changing files."""
import argparse
import json
import os
from pathlib import Path, PureWindowsPath
import re

LIST_FILE = 'recommended.json'
RECORD = '已装技能.json'
READ_LIMIT = 25_000
NAME = re.compile(r'[a-z0-9][a-z0-9-]*')
# Folders an AI program reads on its own inside a project. The software looks in the same two places for every member.
PROJECT_DIRS = ('.agents/skills', '.claude/skills')
USAGE = '用法：python {kit}/tool.py skills list / search <关键词> / read <技能名> [相对路径]'
DESCRIBE = 90   # list 和 search 里一份做法的简介最多几个字，多出的截掉；软件自带的做法简介不超过这个数，测试管着（截掉的尾巴里可能正好是要搜的词）


class Problem(ValueError):
    pass


def builtin_root():
    """The software's own ways of working, one folder per kind of job (presets/做法/<name>/SKILL.md). A project's or the user's
    skill of the same name comes first."""
    return Path(os.environ.get('CREATOR_BUILTIN_SKILLS_DIR') or Path(__file__).resolve().parents[2] / 'presets' / '做法').resolve()


def preset_root():
    """The software's one-click presets (presets/预设/<id>/): each is a skill folder with a SKILL.md and a parameter table (预设.json). Listed here as preset-<id>; running one is `preset start`."""
    return Path(os.environ.get('CREATOR_PRESETS_DIR') or Path(__file__).resolve().parents[2] / 'presets' / '预设').resolve()


def skill_root():
    return Path(os.environ.get('CREATOR_SKILLS_DIR') or Path(__file__).resolve().parents[2] / 'presets' / 'skills').resolve()


def read_object(path, *, missing=False):
    try:
        value = json.loads(path.read_text(encoding='utf-8-sig'))
        if isinstance(value, dict):
            return value
    except FileNotFoundError:
        if missing:
            return {}
    except (OSError, ValueError, RecursionError):
        pass
    raise Problem(f'{path.name} 读不出来，请检查 JSON 格式。')


def load_list(root):
    """The recommended list that ships with the software. It holds no skill text, only where to get each one."""
    if not root.is_dir():
        raise Problem('找不到技能推荐列表所在的目录。')
    index = read_object(contained(root, LIST_FILE))
    if index.get('version') != 2 or not all(isinstance(index.get(k), list) for k in ('groups', 'skills')):
        raise Problem('技能推荐列表格式有误。')
    return index


def find_recommended(index, name):
    for skill in index['skills']:
        if skill['id'] == name:
            return skill
    raise Problem('推荐列表里没有这个技能。')


def contained(root, relative):
    """Resolve before opening. Also reject Windows drives and streams on other hosts."""
    windows = PureWindowsPath(relative)
    if not relative or windows.anchor or ':' in relative or '..' in windows.parts:
        raise Problem('路径必须留在原目录内，请使用相对路径。')
    try:
        target = root.joinpath(*windows.parts).resolve()
    except (OSError, RuntimeError, ValueError):
        raise Problem('这个路径读不出来。') from None
    if target == root or not target.is_relative_to(root):
        raise Problem('路径越界，请选择原目录内的文件。')
    return target


def attachments(folder):
    """The skill's other files. Folders that are links or junctions are not walked into: rglob goes through a junction,
    and one that points back at its own skill folder lists loop/loop/loop/... until the path is too long."""
    found = []
    for here, dirs, files in os.walk(folder):
        dirs[:] = [d for d in dirs if not is_link(Path(here) / d)]
        for name in files:
            relative = (Path(here) / name).relative_to(folder).as_posix()
            if relative != 'SKILL.md':
                try:
                    if contained(folder, relative).is_file():
                        found.append(relative)
                except Problem:
                    continue
    return sorted(found)


def limited(text, limit):
    if len(text) <= limit:
        return text
    ending = f'\n\n（已截断，输出上限为 {limit} 字。）'
    return text[:limit - len(ending)] + ending


def read_text(path, limit):
    try:
        if not path.is_file():
            raise Problem('找不到这个技能文件。')
        with path.open(encoding='utf-8-sig') as stream:
            return limited(stream.read(limit + 1), limit)
    except UnicodeError:
        raise Problem('这个文件是随附资产，无法作为文字读取。') from None
    except OSError:
        raise Problem('这个技能文件读不出来。') from None


def front(entry, key='description'):
    """One field from the front of SKILL.md (name, description…), whole. Empty when there is none."""
    try:
        with entry.open(encoding='utf-8-sig') as stream:
            head = stream.read(4096)
    except (OSError, UnicodeError):
        return ''
    block = re.match(r'---\r?\n(.*?)\r?\n---', head, re.S)
    found = re.search(rf'^{key}\s*:\s*(.*(?:\n[ \t]+.*)*)', block.group(1), re.M) if block else None
    text = re.sub(r'^[>|][+-]?\s*', '', found.group(1).strip()) if found else ''
    return re.sub(r'\s+', ' ', text).strip('"\' ')


def describe(entry):
    """The description from the front of SKILL.md, shortened. Empty when there is none."""
    text = front(entry)
    return text[:DESCRIBE] + ('…' if len(text) > DESCRIBE else '')


def candidate_folders(user, work):
    """Every skill folder worth looking at, with where it is. Project folders are scanned whole, because every AI program
    reads them on its own. Elsewhere on this computer only the exact folders this software installed are offered."""
    found = []
    if work:
        for relative in PROJECT_DIRS:
            base = Path(work).resolve() / relative
            try:
                if base.is_dir():
                    found.extend((child, '当前项目') for child in sorted(base.iterdir()))
            except OSError:
                continue
    try:
        record = read_object(user / RECORD, missing=True).get('installed', {}) if user else {}
    except Problem:
        record = {}
    for row in record.values() if isinstance(record, dict) else ():
        for place in row.get('places', []) if isinstance(row, dict) else ():
            if isinstance(place, dict) and place.get('folder') is None and isinstance(place.get('dir'), str):
                found.append((Path(place['dir']), '本机'))
    builtin = builtin_root()
    try:
        if builtin.is_dir():
            found.extend((child, '软件自带') for child in sorted(builtin.iterdir()))
    except OSError:
        pass
    try:
        if preset_root().is_dir():
            found.extend((child, '软件自带预设') for child in sorted(preset_root().iterdir()))
    except OSError:
        pass
    return found


def is_link(path):
    """A symbolic link or a Windows directory junction (Python 3.11 has no os.path.isjunction: the mount-point tag says it)."""
    if os.path.islink(path):
        return True
    isjunction = getattr(os.path, 'isjunction', None)
    if isjunction:
        return isjunction(path)
    try:
        return getattr(os.lstat(path), 'st_reparse_tag', 0) == 0xA0000003   # IO_REPARSE_TAG_MOUNT_POINT
    except OSError:
        return False


def installed_skills(user, work):
    rows, seen = [], set()
    root = Path(work).resolve() if work else None
    for folder, where in candidate_folders(user, work):
        name = ('preset-' if where == '软件自带预设' else '') + folder.name
        if name in seen or not NAME.fullmatch(name) or is_link(folder) or not folder.is_dir():
            continue
        real = folder.resolve()
        if where == '当前项目' and not (root and real.is_relative_to(root)):
            continue   # a link in the project (a member can make one) that leads out of it is not a skill of the project
        if (where == '软件自带' and not real.is_relative_to(builtin_root())) or (where == '软件自带预设' and not real.is_relative_to(preset_root())):
            continue
        if where == '软件自带预设':
            try:
                if read_object(folder / '预设.json', missing=True).get('retired'):
                    continue
            except Problem:
                continue
        entry = folder / 'SKILL.md'
        if entry.is_file() and not is_link(entry) and entry.resolve().is_relative_to(real):
            seen.add(name)
            rows.append(dict(id=name, folder=real, entry=entry, where=where, summary=describe(entry), full=front(entry)))
    return rows


def find_skill(rows, name):
    for skill in rows:
        if skill['id'] == name:
            return skill
    raise Problem('这个技能没装。先用 list 看已装的技能，或者请用户在设置的「技能推荐」里装一个。')


class Parser(argparse.ArgumentParser):
    def error(self, message):
        raise Problem(USAGE)


def parse(args):
    parser = Parser(add_help=False, allow_abbrev=False)
    commands = parser.add_subparsers(dest='command', required=True, parser_class=Parser)
    commands.add_parser('list', add_help=False, allow_abbrev=False)
    commands.add_parser('search', add_help=False).add_argument('words', nargs='+')
    reading = commands.add_parser('read', add_help=False)
    reading.add_argument('name')
    reading.add_argument('path', nargs='?')
    return parser.parse_args(args)


def pairs_of(text):
    """一个词拆成相邻两个字一组：「风格分析」→ 风格、格分、分析。只有一个字的就是它自己。"""
    s = re.sub(r'\s+', '', text)
    return {s[i:i + 2] for i in range(len(s) - 1)} or ({s} if s else set())


# 只索引内置做法，用户同名技能仍按自己的简介搜。
ALIASES = {
    'understand-footage': '剪电影 电影剪辑 影视剪辑 影视解说 反应镜头 人物代称 真人秀 综艺 剧情 长片 长视频 长篇剪辑 群像 外号 别名 代称 人物关系 角色 快切 对应人物 素材理解',
    'pre-record-prep': '讲义 备料 预切 对照页',
    'voiceover-cut': '中英文口播 中文口播 英文口播 英语口播 配音精剪 english voiceover 剪口播 剪录音 剪播客 去重录 气口 修音',
    'voiceover-to-film': '中英文口播 中文口播 英文口播 英语口播 口播配画面 剪口播 去重录',
}


def keywords(skill):
    alias = ALIASES.get(skill['id'], '') if skill['where'] == '软件自带' else ''
    return '\n'.join((skill['id'], skill['full'], alias)).casefold()


def listing(rows, args):
    query = ' '.join(args.words).strip().casefold() if args.command == 'search' else None
    if query == '':
        raise Problem('请填写要搜索的关键词。')
    line = lambda skill: f"{skill['id']}  {skill['summary']}（{skill['where']}）"   # noqa: E731
    lines = [line(s) for s in rows if query is None or all(w in keywords(s) for w in query.split())]
    if query and not lines and rows:
        grams = set().union(*(pairs_of(w) for w in query.split()))
        chars = set(query.replace(' ', ''))

        def score(skill):
            text = keywords(skill)
            return sum(g in text for g in grams), len(chars.intersection(text))

        ranked = sorted(rows, key=score, reverse=True)
        near = [s for s in ranked if score(s)[0]]
        if near:
            head = f'没有完全对上「{query}」的，下面是沾边的。用 skills list 看全部。'
        elif len(rows) <= 3:
            head = f'没有沾边「{query}」的，下面是全部 {len(rows)} 份：'
        else:
            head = f'没有完全对上「{query}」的，列出三个候选。用 skills list 看全部。'
        lines = [head] + [line(s) for s in (ranked if len(rows) > 3 else near or ranked)[:3]]
    if not lines:
        lines = ['没有符合条件的已装技能。', '用户可以在设置的「技能推荐」里挑选并安装。']
    return '\n'.join([*lines, '', '用法：python {kit}/tool.py skills read <技能名>'])


def run(args, ctx):
    if args[:1] in (['-h'], ['--help'], ['help']):
        return USAGE, 0   # 顶层问写法也退 0（-h、--help、help 都算问写法）
    if len(args) > 1 and args[0] in ('list', 'search', 'read') and args[1] in ('--help', '-h') + (('help',) if args[0] != 'search' else ()):
        return USAGE, 0   # 子命令后面问写法：照实打出写法、退出码 0；search help 是搜「help」
    try:
        args = parse(args)
        user = os.environ.get('CREATOR_USER_DIR')
        rows = installed_skills(Path(user) if user else None, ctx.get('work'))
        if args.command != 'read':
            return listing(rows, args), 0
        skill = find_skill(rows, args.name)
        if args.path is not None:
            return read_text(contained(skill['folder'], args.path), READ_LIMIT), 0
        if skill['where'] == '软件自带预设' and callable(ctx.get('preset_text')):
            body = ctx['preset_text'](skill['folder'], ctx.get('work'), ctx.get('job'))
            if body:
                return limited(body, READ_LIMIT), 0
        files = attachments(skill['folder'])
        appendix = '\n\n随附文件\n' + '\n'.join(files) if files else ''
        appendix = limited(appendix, READ_LIMIT // 2)
        return read_text(skill['entry'], READ_LIMIT - len(appendix)) + appendix, 0
    except Problem as error:
        return str(error), 1
    except (KeyError, TypeError, OSError, RuntimeError, ValueError):
        return '已装技能的记录格式有误。', 1
