"""Which AI programs and model services this software works with: presets/ai_support.json is the one source, this renders it.

    python -B -m tools.ai_support                 checks the data and writes docs/支持的AI.md
    python -B -m tools.ai_support --out <file>    also writes the same table there
A row names the base, the ACP sheet or the route presets it runs on; every one of them must exist (problems()), so the table never
promises what the code does not have.
"""
import json
import sys
from pathlib import Path

ROOT = Path(__file__).resolve().parents[1]
DATA = ROOT / 'presets' / 'ai_support.json'
DOC = ROOT / 'docs' / '支持的AI.md'
LEVELS = ('没验过', '装得上', '说得了话', '调得了工具', '做完一件真活')
WAYS = dict(base='软件里有专门的底座', acp='ACP 接入单（软件自带）', key='填 Key（线路预设）', none='现在接不了')


def rows():
    data = json.loads(DATA.read_text(encoding='utf-8'))
    return data['rows'], data.get('checked', '')


def problems():
    """What in the data does not match the code: a base, sheet or preset it names that is not there."""
    from core import bases
    from tools.runtime_boot import install
    install()
    out, seen = [], set()
    for row in rows()[0]:
        if row['id'] in seen:
            out.append(f'{row["id"]} 出现了两次')
        seen.add(row['id'])
        if row['connect'] not in WAYS or row['level'] not in range(len(LEVELS)) or row['region'] not in ('国内', '国外'):
            out.append(f'{row["id"]} 的 connect、level 或 region 不对')
        for name in row.get('base') or []:
            if name not in bases.CLASSES and name not in bases.ALL.factories:
                out.append(f'{row["id"]} 写的底座 {name} 不存在')
        if row.get('acp') and not (ROOT / 'presets' / 'acp' / f'{row["acp"]}.json').is_file():
            out.append(f'{row["id"]} 写的接入单 presets/acp/{row["acp"]}.json 不存在')
        for preset in row.get('key') or []:
            if not (ROOT / 'presets' / 'routes' / f'{preset}.json').is_file():
                out.append(f'{row["id"]} 写的线路预设 presets/routes/{preset}.json 不存在')
        if row['connect'] == 'acp' and not row.get('acp') or row['connect'] == 'key' and not row.get('key') or row['connect'] == 'base' and not row.get('base'):
            out.append(f'{row["id"]} 的 connect 和写的东西对不上')
    from core.bases import acp
    for sheet_id, (_, problem, _) in acp.sheets().items():
        if problem:
            out.append(f'接入单 {sheet_id} 有问题：{problem}')
    return out


def joined(row):
    return '已接' if row['connect'] in ('base', 'key') else '有接入单，装上就能用' if row['connect'] == 'acp' else '没接'


def how(row):
    parts = [WAYS[row['connect']]]
    if row.get('base'):
        parts.append('底座 ' + '、'.join(f'`{b}`' for b in row['base']))
    if row.get('acp'):
        parts.append(f'接入单 `presets/acp/{row["acp"]}.json`')
    if row.get('key'):
        parts.append('预设 ' + '、'.join(f'`{k}`' for k in row['key']))
    if row.get('also'):
        parts.append(row['also'])
    return '；'.join(parts)


def render():
    got, checked = rows()
    lines = ['# 小薇支持哪些 AI', '',
             f'这张表由 `presets/ai_support.json` 生成（`python -B -m tools.ai_support`），是「支持哪些 AI」的唯一出处。'
             '「验到哪一步」分五级：没验过、装得上、说得了话、调得了工具、做完一件真活。按用的人多少排，国内创作者为主。', '',
             '没列在这里、但会说 ACP 的程序，写一张接入单就能接，见 `docs/接入新的AI.md`。', '']
    for kind, head in (('program', '能当成员的 AI 程序'), ('service', '模型服务（填 Key，由已接好的程序来跑）')):
        lines += [f'## {head}', '', '| 名字 | 哪家 | 国内国外 | 是什么 | 怎么接 | 接上没有 | 验到哪一步 | 依据 | 差什么 |', '| --- | --- | --- | --- | --- | --- | --- | --- | --- |']
        for row in sorted((r for r in got if r['kind'] == kind), key=lambda r: (r['rank'], r['id'])):
            cell = lambda s: str(s or '').replace('|', '／').replace('\n', ' ')  # noqa: E731
            lines.append(f'| {cell(row["title"])} | {cell(row["maker"])} | {row["region"]} | {cell(row["what"])} | {cell(how(row))} | {joined(row)} | '
                         f'{LEVELS[row["level"]]} | {cell(row.get("evidence"))} | {cell(row.get("missing"))} |')
        lines.append('')
    return '\n'.join(lines)


def main():
    found = problems()
    if found:
        print('\n'.join(found))
        return 1
    text = render()
    DOC.write_text(text, encoding='utf-8', newline='\n')
    if '--out' in sys.argv:
        Path(sys.argv[sys.argv.index('--out') + 1]).write_text(text, encoding='utf-8', newline='\n')
    print(f'写好了 {DOC}')
    return 0


if __name__ == '__main__':
    sys.exit(main())
