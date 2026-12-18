"""gfx style：样式文件怎么写，要的话把一份默认的写到项目里的 时间线/图形样式.json。"""
import json

from .common import Bad, DEFAULT_STYLE, STYLE_FILE, STYLE_HELP, load_style, own_folder

USAGE = 'gfx style [--write]'


def run(args, ctx):
    if args not in ([], ['--write']):
        raise Bad('只认 gfx style 或 gfx style --write。写法：' + USAGE)
    from pathlib import Path
    work = Path(ctx['work'])
    path = work / STYLE_FILE
    lines = ['图形样式：所有 gfx 命令都读项目里的 时间线/图形样式.json（有的话），再被命令的 --style 文件盖过。只写要改的几项，没写的用默认值。',
             '能写的项和默认值：']
    lines += [f'- {k}：{json.dumps(v, ensure_ascii=False)}  {STYLE_HELP[k]}' for k, v in DEFAULT_STYLE.items()]
    if args:
        if path.exists():
            raise Bad(f'{STYLE_FILE} 已经有了，没有覆盖。要改就直接改这个文件。')
        own_folder(work, Path(STYLE_FILE).parent.as_posix())   # 时间线/ 是指到项目外的联接时不写
        path.write_bytes((json.dumps(DEFAULT_STYLE, ensure_ascii=False, indent=2) + '\n').encode('utf-8'))
        lines.append(f'已把默认值写到 {STYLE_FILE}，按用户的偏好改里面的值（项目里的相对路径写字体文件，比如 素材/字体/某字体.ttf）。')
    else:
        now, note = load_style(work)
        lines.append(f'这个项目现在：{note}。' + ('' if now == DEFAULT_STYLE else '有和默认不一样的项：' + '、'.join(k for k in now if now[k] != DEFAULT_STYLE[k]) + '。'))
    return '\n'.join(lines), 0
