"""首页小组件：出模板、照标准查、放到首页（复制进用户文件夹的 小组件/，软件首页从那里读）。标准见同一个文件夹的 标准.md、标准.json。"""
import json
import os
import re
import shutil
import uuid
from pathlib import Path

HERE = Path(__file__).resolve().parent
RULES = json.loads((HERE / '标准.json').read_text(encoding='utf-8'))
DIR = '小组件'
USAGE = ('用法：widget 标准 | widget new 编号 [--name 名字] [--size s|m|l] | widget check 文件夹 | widget put 文件夹 | widget list | widget remove 编号。'
         '文件夹相对工作目录写，比如 小组件/today-todo。')


class Bad(Exception):
    pass


def linked(path):
    if os.path.islink(path):
        return True
    junction = getattr(os.path, 'isjunction', None)
    return bool(junction and junction(path))


def inside(work, rel):
    """工作目录里的一个文件夹（不许是链接，路上也不许有链接）。"""
    if not rel or '\x00' in rel:
        raise Bad('要写小组件的文件夹，相对工作目录，比如 小组件/today-todo。')
    work = Path(work).resolve()
    target = (work / rel).resolve()
    if target != work and work not in target.parents:
        raise Bad(f'{rel} 在工作目录外面，小组件要在项目里做。')
    p = work
    for part in target.relative_to(work).parts:
        p = p / part
        if linked(p):
            raise Bad(f'{rel} 路上有链接，小组件文件夹要是普通文件夹。')
    if not target.is_dir():
        raise Bad(f'找不到文件夹 {rel}。先运行 widget new 出一份模板。')
    return target


def read(folder):
    """文件夹里的文件：只认标准里的几个名字、普通文件、不超过上限。和软件那边（shell/lite/widgets-host.cjs 的 readDir）同一把尺。"""
    files = {}
    for p in sorted(folder.iterdir()):
        spec = RULES['files'].get(p.name)
        if spec is None:
            raise Bad(f'小组件文件夹里只能有 {"、".join(RULES["files"])}，多了「{p.name}」。')
        if linked(p) or not p.is_file() or os.stat(p).st_nlink > 1:
            raise Bad(f'「{p.name}」要是普通文件。')
        if p.stat().st_size > spec['max']:
            raise Bad(f'「{p.name}」太大了，最多 {spec["max"]} 字节。')
        files[p.name] = p.read_text(encoding='utf-8')
    return files


def check(files):
    """照 标准.json 查，回 (说明书, [原因…])。和 widgets-host.cjs 的 check 一条一条对应（两边测试用同一批坏样例）。"""
    why = []
    for name, spec in RULES['files'].items():
        if spec['need'] and not isinstance(files.get(name), str):
            why.append(f'少了 {name}。')
        if isinstance(files.get(name), str) and len(files[name].encode('utf-8')) > spec['max']:
            why.append(f'{name} 太大了，最多 {spec["max"]} 字节。')
    for name in files:
        if name not in RULES['files']:
            why.append(f'不认识的文件 {name}。')
    spec = None
    if isinstance(files.get('widget.json'), str):
        try:
            spec = json.loads(files['widget.json'].lstrip('﻿'))
            if not isinstance(spec, dict):   # 写成 null、数字、列表都不收（null 原来会漏过去）
                why.append('widget.json 要是一个对象。')
                spec = None
        except ValueError:
            why.append('widget.json 不是合格的 JSON。')
    if spec is not None:
        for k in spec:
            if k not in ('standard', 'id', 'name', 'size', 'data', 'actions', 'about'):
                why.append(f'widget.json 里不认识「{k}」。')
        if spec.get('standard') != RULES['standard'] or isinstance(spec.get('standard'), bool):
            why.append(f'widget.json 的 standard 要写 {RULES["standard"]}。')
        if not isinstance(spec.get('id'), str) or not re.search(RULES['id'], spec['id']):
            why.append('id 要是小写英文字母开头、2 到 32 个小写字母数字或减号。')
        name = spec.get('name')
        if not isinstance(name, str) or not name.strip() or len(name) > RULES['name_max']:
            why.append(f'name 要写 1 到 {RULES["name_max"]} 个字。')
        if not isinstance(spec.get('size'), str) or spec.get('size') not in RULES['sizes']:
            why.append(f'size 只能是 {"、".join(RULES["sizes"])}。')
        for k, table, what in (('data', RULES['data'], '数据'), ('actions', RULES['actions'], '动作')):
            v = spec.get(k, [])
            if not isinstance(v, list) or any(not isinstance(x, str) for x in v):
                why.append(f'{k} 要是一个列表。')
                continue
            for x in v:
                if x not in table:
                    why.append(f'没有叫「{x}」的{what}，能用的：{"、".join(table)}。')
        about = spec.get('about')
        if about is not None and (not isinstance(about, str) or len(about) > 200):
            why.append('about 最多 200 个字。')
    for name, text in files.items():
        if not isinstance(text, str):
            continue
        for b in RULES['banned'].get('all', []) + RULES['banned'].get(name, []):
            if re.search(b['re'], text, re.I if name == 'view.html' else 0):
                why.append(f'{name}：{b["why"]}。')
    return (None if why else spec), list(dict.fromkeys(why))


def home():
    """用户文件夹里的 小组件/（环境变量 CREATOR_USER_DIR 指的地方，软件替成员设好）。项目里的人写不到这里。"""
    raw = os.environ.get('CREATOR_USER_DIR', '').strip()
    if not raw or linked(raw):
        raise Bad('现在放不到首页：软件没告诉插件用户文件夹在哪，或者那个位置是个链接。请用户从软件里打开项目再试。')
    base = Path(raw) / DIR
    if linked(base):
        raise Bad('现在放不到首页：首页小组件的位置是个链接。')
    return base


def lead(ctx):
    return ctx.get('seat') in (None, 'owner', 'viola')


def new(work, args):
    import argparse
    p = argparse.ArgumentParser(prog='widget new', add_help=False)
    p.add_argument('id')
    p.add_argument('--name', default='')
    p.add_argument('--size', default='m')
    try:
        a = p.parse_args(args)
    except SystemExit:
        raise Bad(USAGE) from None
    if not re.search(RULES['id'], a.id):
        raise Bad('编号要是小写英文字母开头、2 到 32 个小写字母数字或减号，比如 today-todo。')
    if a.size not in RULES['sizes']:
        raise Bad(f'--size 只能是 {"、".join(RULES["sizes"])}。')
    name = (a.name or a.id).strip()[:RULES['name_max']]
    target = Path(work).resolve() / DIR / a.id
    if linked(target.parent):   # 项目里的 小组件/ 是个链接：模板会写到项目外面去
        raise Bad(f'项目里的 {DIR} 是个链接，不在这里出模板。')
    if target.exists():
        raise Bad(f'{DIR}/{a.id} 已经有了，直接改它，或者换一个编号。')
    target.mkdir(parents=True)
    for src in sorted((HERE / '模板').iterdir()):
        text = src.read_text(encoding='utf-8')
        if src.name == 'widget.json':
            spec = json.loads(text)
            spec.update(id=a.id, name=name, size=a.size)
            text = json.dumps(spec, ensure_ascii=False) + '\n'
        else:
            text = text.replace("'__NAME__'", json.dumps(name, ensure_ascii=False))
        (target / src.name).write_text(text, encoding='utf-8')
    return f'出好了 {DIR}/{a.id}/（widget.json、view.html、view.js、view.css）。照用户要的改，再 widget check {DIR}/{a.id}，查过了 widget put {DIR}/{a.id}。'


def verified(folder, ident):
    if linked(folder):
        raise Bad('小组件目录是链接，已保留。')
    files = read(folder)
    if (check(files)[0] or {}).get('id') != ident:
        raise Bad('没法确认这是原来的小组件，已保留。')
    return files


def discard(folder, ident):
    for name in verified(folder, ident):
        (folder / name).unlink()
    folder.rmdir()


def put(work, rel, ctx):
    if not lead(ctx):
        raise Bad('只有带队的成员能把小组件放到首页。做好以后交给带队的，让它运行 widget put。')
    folder = inside(work, rel)
    spec, why = check(read(folder))
    if why:
        raise Bad('还不能放，先改这几处：\n- ' + '\n- '.join(why))
    if folder.name != spec['id']:
        raise Bad(f'文件夹名要和 widget.json 的 id 一样（现在一个是 {folder.name}、一个是 {spec["id"]}）。')
    base = home()
    target = base / spec['id']
    if linked(target):
        raise Bad('首页上这个编号的位置是个链接，放不进去。')
    if target.exists() and not (target / 'widget.json').is_file():
        raise Bad(f'首页上 {spec["id"]} 这个位置放着别的东西（不是小组件），没动它。')
    # 先把新的完整复制一份，再换上去：复制失败旧版还在
    base.mkdir(parents=True, exist_ok=True)
    count = 0
    for entry in base.iterdir():
        if entry.name.startswith('.') or entry == target or not entry.is_dir() or linked(entry):
            continue
        try:
            verified(entry, entry.name)
        except (Bad, UnicodeError):
            continue
        count += 1
    if count >= RULES['most']:
        raise Bad(f"首页最多放 {RULES['most']} 个自建小组件，请先拿掉一个。")
    tmp, old = base / f'.{uuid.uuid4().hex}.new', base / f'.{spec["id"]}.old'

    def restore():
        try:
            old.rename(target)
        except OSError:
            raise Bad(f'旧版暂时放不回首页，备份留在 {DIR}/{old.name}。请关掉占用它的程序后重试。') from None

    if linked(old):
        raise Bad('首页小组件的备份位置是个链接，放不进去。')
    if old.exists():
        if (check(read(old))[0] or {}).get('id') != spec['id']:
            raise Bad(f'无法核对旧版，保留了 {DIR}/{old.name}。')
        if not target.exists():
            restore()
        elif (check(read(target))[0] or {}).get('id') == spec['id']:
            discard(old, spec['id'])
        else:
            raise Bad(f'首页小组件不完整，保留了 {DIR}/{old.name}。')
    try:
        shutil.copytree(folder, tmp)
        replaced = target.exists()
        if replaced:
            verified(target, spec['id'])
            target.rename(old)
        try:
            tmp.rename(target)
        except OSError:
            if replaced:
                restore()
            raise
        if replaced:
            discard(old, spec['id'])
    finally:
        if tmp.exists():
            shutil.rmtree(tmp, ignore_errors=True)
    if 'emit' in ctx:
        ctx['emit']('put', id=spec['id'], name=spec['name'])
    return f'放好了：「{spec["name"]}」在软件首页最上面那一条（首页开着的话几秒内换上，回到首页也会重读）。项目里的 {rel} 留着，改了再 put 一次就换成新的。'


def run(args, ctx):
    try:
        if not args or args[0] in ('help', '-h', '--help'):
            return USAGE, 0 if args else 1
        cmd, rest = args[0], args[1:]
        work = ctx['work']
        if cmd in ('标准', 'standard'):
            return (HERE / '标准.md').read_text(encoding='utf-8').replace('{kit}', ctx.get('kit') or '{kit}')
        if cmd == 'new':
            return new(work, rest)
        if cmd == 'check':
            if len(rest) != 1:
                raise Bad(USAGE)
            spec, why = check(read(inside(work, rest[0])))
            return (f'合标准：「{spec["name"]}」（{spec["id"]}，{spec["size"]}）。可以 widget put {rest[0]}。' if not why
                    else ('不合标准，改这几处：\n- ' + '\n- '.join(why), 1))
        if cmd == 'put':
            if len(rest) != 1:
                raise Bad(USAGE)
            return put(work, rest[0], ctx)
        if cmd == 'list':
            base = home()
            names = []
            for d in sorted(base.iterdir()) if base.is_dir() else []:
                try:
                    spec = json.loads((d / 'widget.json').read_text(encoding='utf-8'))
                    names.append(f'{d.name}：{spec.get("name", "")}')
                except (OSError, ValueError):
                    names.append(f'{d.name}：（读不出来，首页不会显示）')
            return '首页上除了软件自带的进度看板，还有：\n' + '\n'.join(names) if names else '首页上只有软件自带的进度看板。'
        if cmd == 'remove':
            if len(rest) != 1 or not re.search(RULES['id'], rest[0]):
                raise Bad(USAGE)
            if not lead(ctx):
                raise Bad('只有带队的成员能从首页拿掉小组件。')
            target = home() / rest[0]
            if not target.is_dir() or linked(target):
                return f'首页上没有 {rest[0]}。', 1
            discard(target, rest[0])
            return f'从首页拿掉了 {rest[0]}。'
        raise Bad(USAGE)
    except Bad as error:
        return str(error), 1
    except OSError as error:
        return f'文件读写出了问题（{type(error).__name__}），这一步没做成。请用户关掉占着文件的程序再试。', 1
