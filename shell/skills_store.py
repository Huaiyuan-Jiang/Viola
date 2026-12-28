"""The recommended skills list for the settings panel: show it, say what installing does, install and remove."""
from contextlib import contextmanager
import json
import os
from pathlib import Path
import re
import sys
import tempfile
import time

from core.bases.base import user_dir
from core.events import claim, let_go, patiently
from core.gate.facts import wrote
from plugins.skills import main as catalog
from shell import skills_install as install

NEEDS_PROGRAM = re.compile(r'npx|npm|命令行|装')   # 「用之前还需要」里写着要另装程序或用 npx 取程序
PUBLIC_FIELDS = ('id', 'title', 'summary', 'group', 'install', 'version', 'license', 'author', 'author_note', 'requires')
HOOK_WHEN = {
    'Stop': '每次回答结束后', 'SubagentStop': '每个子任务结束后', 'PreToolUse': '每次用工具之前',
    'PostToolUse': '每次用完工具之后', 'UserPromptSubmit': '每次你发出消息时', 'SessionStart': '每次开始新对话时',
    'SessionEnd': '每次对话结束时',
}
TEXT_INSTALLS = {
    'curl-pipe': '下载后立刻运行安装脚本（curl … | sh）', 'irm-iex': '下载后立刻运行 PowerShell 安装脚本（irm … | iex）',
    'npm-global': '用 npm 全局安装程序', 'sudo': '用管理员权限（sudo）运行命令',
    'pip-install': '用 pip 安装 Python 包', 'brew': '用 brew 安装程序',
}
FILE_NAMES = ('目录', '文件')


@contextmanager
def locked(path):
    deadline = time.monotonic() + 5
    while (lock := claim(path.parent / '.skills.lock')) is None:
        if time.monotonic() >= deadline:
            raise catalog.Problem('正在保存技能记录，等一下再试。')
        time.sleep(0.05)
    try:
        yield
    finally:
        let_go(lock)


def save(path, value):
    path.parent.mkdir(parents=True, exist_ok=True)
    fd, temp = tempfile.mkstemp(dir=path.parent, prefix='.skills-', suffix='.tmp')
    try:
        with os.fdopen(fd, 'w', encoding='utf-8') as stream:
            json.dump(value, stream, ensure_ascii=False, indent=2, allow_nan=False)
            stream.write('\n')
            stream.flush()
            os.fsync(stream.fileno())
        wrote(path, Path(temp).read_bytes())   # 先留回执再换上：用户在窗口里装的，成员干活时一轮结束不被当成成员改的放回去
        patiently(lambda: os.replace(temp, path))
    finally:
        Path(temp).unlink(missing_ok=True)


def project_folder(folder):
    if folder is None:
        return None
    if not isinstance(folder, str) or not folder or not Path(folder).is_absolute() or not Path(folder).is_dir():
        raise catalog.Problem('找不到当前项目文件夹。')
    return str(Path(folder).resolve())


def size_text(total):
    if total < 1024 * 1024:
        return f'{max(1, round(total / 1024))} KB'
    return f'{total / 1024 / 1024:.1f} MB'


def source_url(skill):
    source = skill['source']
    path = '' if source['path'] in ('', '.') else '/' + source['path']
    return f"https://github.com/{source['repo']}/tree/{source['commit']}{path}"


def warnings(skill):
    """What running this skill can do on the user's computer, in plain words. Hooks come first because they need no decision from the AI."""
    risk = skill.get('risk') or {}
    found = []
    for hook in risk.get('hooks', []):
        when = HOOK_WHEN.get(hook.get('event'), f"在“{hook['event']}”时" if hook.get('event') else '在特定时刻')
        command = f"：{hook['command']}" if hook.get('command') else ''
        found.append(dict(kind='hook', title='自动运行的脚本，请特别留意',
                          text=f'它设置了一个自动动作：在 Claude Code 里，{when}会自动运行一个脚本{command}。这不是 AI 临时决定的，装好以后就会发生。'))
    scripts = risk.get('scripts', [])
    if scripts:
        shown = '、'.join(scripts[:3]) + ('等' if len(scripts) > 3 else '')
        found.append(dict(kind='scripts', title='会运行脚本',
                          text=f'它附带 {len(scripts)} 个脚本文件（{shown}）。AI 按说明做事时，可能会在你的电脑上运行它们。'))
    if risk.get('allowed_tools'):
        found.append(dict(kind='tools', title='预先放行了命令',
                          text=f"它声明可以直接使用 {risk['allowed_tools']}。在 Claude Code 里用到这些时，不会再逐次问你。"))
    kinds = [TEXT_INSTALLS[kind] for kind in TEXT_INSTALLS if kind in (risk.get('text_installs') or {})]
    if kinds:
        found.append(dict(kind='installs', title='会让 AI 装别的程序',
                          text=f"说明里写到了这些步骤：{'；'.join(kinds)}。AI 照着做，就会在你的电脑上装东西。"))
    return found


def plain_text_line(skill):
    """What to say about a skill that has no script, hook or install step of its own. It must agree with what it says it still needs."""
    needs = ' '.join(str(item) for item in skill.get('requires') or [])
    if 'npx' in needs:
        return '它自己只有文字说明，没有脚本，但用的时候会通过 npx 从网上取程序并运行。'
    if NEEDS_PROGRAM.search(needs):
        return '它自己只有文字说明，没有脚本，但它要用到另外装的程序，AI 照说明做时会在你的电脑上运行那个程序。'
    return '它只有文字说明，没有脚本，也没有会自动运行的东西。'


def target_rows(skill, folder, record, home):
    rows = []
    for key, (where, relative, readers) in install.TARGETS.items():
        if where == 'project' and not folder:
            continue
        path = install.target_dir(key, folder, home) / skill['id']
        names = '、'.join(install.PROGRAMS[name] for name in readers)
        state = install.place_state(skill, key, folder, record, home)
        if where == 'project':
            label = f'当前项目，给 {names} 用'
            effect = f'会在项目文件夹里多出 {relative}/{skill["id"]}。你在软件外面用这些程序打开这个文件夹时，也会读到它。'
        else:
            label = f'{names} 共用的公共技能文件夹' if len(readers) > 1 else f'{names} 的公共技能文件夹'
            effect = (f'会装到你电脑上的 {path.parent}，不只影响本软件：你在软件外面用 {names}，每个项目都会读到它。')
        rows.append(dict(key=key, group=where, label=label, effect=effect, path=str(path), state=state,
                         shared=len(readers) > 1))
    return rows


class SkillsStore:
    before_write = None

    def __init__(self, root=None, user=None, home=None, fetch=install.download):
        self.root = Path(root).resolve() if root is not None else catalog.skill_root()
        self.user = Path(user) if user is not None else user_dir()
        self.home = Path(home) if home is not None else None
        self.fetch = fetch
        self.index = catalog.load_list(self.root)

    def skill(self, name):
        return catalog.find_recommended(self.index, name)

    def mine(self, skill, folder, record):
        """Where this skill is installed now: only spots that still hold a SKILL.md, and only this project's own."""
        rows = []
        for place in install.places(record, skill['id']):
            path = Path(place.get('dir', ''))
            if place.get('folder') not in (None, folder) or not (path / 'SKILL.md').is_file():
                continue
            key = place.get('target')
            where, relative, readers = install.TARGETS.get(key, ('', '', []))
            rows.append(dict(key=key, dir=str(path), where='当前项目' if where == 'project' else '全局',
                             current=place.get('tree_sha256') == skill['tree_sha256']))
        return rows

    def status(self, folder=None):
        folder = project_folder(folder)
        record = install.read_record(self.user)
        try:
            if record or install.unfinished(self.user):
                with locked(Path(self.user) / install.RECORD):
                    install.settle(self.user, save, self.home)
                    record = install.read_record(self.user)
                    keys = {p.get('target') for row in record.values() for p in row['places']
                            if p.get('folder') in (None, folder)}
                    for key in keys & install.TARGETS.keys():
                        if install.stays_inside(key, folder, self.home):
                            install.sweep(install.target_dir(key, folder, self.home), older_than=3600, record=record, skills=self.index['skills'],
                                          save=lambda: save(Path(self.user) / install.RECORD, {'version': 1, 'installed': record}))
        except Exception:  # 恢复失败保留原件，仍能查看列表
            pass
        rows = []
        for skill in self.index['skills']:
            row = {field: skill.get(field, '') for field in PUBLIC_FIELDS}
            source = skill['source']
            row.update(
                source={'repo': source['repo'], 'url': source_url(skill), 'commit': source['commit'][:7], 'date': source.get('date', '')},
                programs=[install.PROGRAMS[name] for name in skill.get('programs', []) if name in install.PROGRAMS],
                warned=bool(warnings(skill)), hooked=any(item['kind'] == 'hook' for item in warnings(skill)), size=size_text(skill.get('total_bytes', 0)), file_count=skill.get('file_count', 0),
                placed=self.mine(skill, folder, record) if skill['install'] == 'auto' else [],
                link=skill.get('link'),
            )
            rows.append(row)
        return {'groups': sorted(self.index['groups'], key=lambda group: group['order']), 'skills': rows,
                'folder': folder, 'checked_on': self.index.get('checked_on', '')}

    def plan(self, name, folder=None):
        """Everything the user should read before agreeing. Writes nothing."""
        skill = self.skill(name)
        if skill['install'] != 'auto':
            raise catalog.Problem('这个技能不提供一键安装，请按它官方页面上的说明自己装。')
        folder = project_folder(folder)
        record = install.read_record(self.user)
        source = skill['source']
        license_line = f"许可：{skill['license']}。作者：{skill['author']}（{skill['author_note']}）。"
        facts = [
            f"来源：GitHub 上的 {source['repo']}，固定在 {source.get('date', '')} 的版本（提交 {source['commit'][:7]}），不会自己更新。",
            license_line + ('使用时要保留作者署名。' if skill['license'].startswith('CC-BY') else ''),
            f"按各家官方文档，这些程序都读得到它：{'、'.join(install.PROGRAMS[name] for name in skill.get('programs', []) if name in install.PROGRAMS)}。我们还没有在每个程序上逐一试过。",
            f"共 {skill['file_count']} 个文件，约 {size_text(skill['total_bytes'])}。装之前会逐个文件核对内容，对不上就一个都不写。",
        ]
        alerts = warnings(skill)
        if not alerts:
            facts.append(plain_text_line(skill))
        return dict(id=skill['id'], title=skill['title'], facts=facts, warnings=alerts, requires=skill.get('requires', []),
                    source_url=source_url(skill), targets=target_rows(skill, folder, record, self.home),
                    note='装好后，软件里的 AI 员工不管用哪家的程序，都能查到并使用它。')

    def install(self, name, keys, folder=None, *, agree=False):
        skill = self.skill(name)
        if skill['install'] != 'auto':
            raise catalog.Problem('这个技能不提供一键安装，请按它官方页面上的说明自己装。')
        if agree is not True:
            raise catalog.Problem('需要你先点确认，才会往电脑里写东西。')
        folder = project_folder(folder)
        done = install.install(skill, keys, folder, self.user, fetch=self.fetch, home=self.home, lock=locked, save=save,
                               before_write=self.before_write)
        return [dict(key=item['target'], dir=item['dir']) for item in done]

    def remove(self, name, key, folder=None):
        skill = self.skill(name)
        return install.remove(skill['id'], key, project_folder(folder), self.user, home=self.home, lock=locked, save=save, skill=skill)


# 页面上叫 id，方法里叫 name
NAMES = {'id': 'name'}
OPS = {
    'status': ('status', (), ('folder',)),
    'plan': ('plan', ('id',), ('folder',)),
    'install': ('install', ('id', 'keys', 'agree'), ('folder',)),
    'remove': ('remove', ('id', 'key'), ('folder',)),
}


def dispatch(store, op, payload):
    if not isinstance(op, str) or op not in OPS or not isinstance(payload, dict):
        raise catalog.Problem('技能操作有误。')
    method, required, optional = OPS[op]
    if not set(required) <= payload.keys() <= set(required + optional):
        raise catalog.Problem('技能操作参数有误。')
    # 按名字传，不按位置：位置错一格，agree 就会落进 folder
    return getattr(store, method)(**{NAMES.get(key, key): value for key, value in payload.items()})


def confirm_write():
    print('ready', flush=True)
    if sys.stdin.readline(8).strip() != 'go':
        raise catalog.Problem('已取消安装。')


def main():
    try:
        request = json.loads(sys.stdin.readline(24_577))
        if not isinstance(request, dict):
            raise catalog.Problem('技能操作有误。')
        store = SkillsStore()
        if request.get('confirm') is True:
            store.before_write = confirm_write
        value = dispatch(store, request.get('op'), request.get('payload', {}))
        result = {'ok': True, 'value': value}
    except catalog.Problem as error:
        result = {'ok': False, 'error': str(error)}
    except (OSError, ValueError, TypeError, KeyError, RuntimeError):
        result = {'ok': False, 'error': '技能操作失败，再试一次。'}
    print(json.dumps(result, ensure_ascii=False))


if __name__ == '__main__':
    main()
