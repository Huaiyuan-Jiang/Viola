"""归档：把一件活的定稿归到指定位置。成片 1080p 只留一份，每一版留一份 480p，工程文件和交付文件各归各的文件夹，交付记录追加一行。"""
import copy
import hashlib
import json
import os
import re
import shutil
import sys
from datetime import datetime, timedelta, timezone
from pathlib import Path

from .new_files import candidates
from .temp_folder import TempFolder
from .common import VIDEO_EXTS, Bad, _is_link, call, inside, out_path, probe_video, tail, copy_new, publish, save_new

ENCODE_WAIT = int(os.environ.get('DELIVER_ENCODE_WAIT') or 600)

DEFAULT_CONFIG = {
    '说明': '归档目录结构。folder 是这件活的文件夹名，{date} 是 20300101 这样的日期，{title} 是标题；root 是放所有归档的位置（项目里的相对路径，命令里用 --to 可以改成别处）。',
    'root': '归档',
    'folder': '{date}_{title}',
    'final_dir': '成片',
    'preview_dir': '480p',
    'project_dir': '工程',
    'delivery_dir': '交付',
    'final_name': '{title}_成片_1080p',
    'preview_name': '{title}_{version}_480p',
    'record': '交付记录.md',
    'preview_height': 480,
}
CONFIG_NAMES = ('归档配置.json', '素材/归档配置.json')
HEADER = '# 交付记录\n\n| 日期 | 交了什么 | 在哪 |\n| --- | --- | --- |\n'
BAD_NAME = re.compile(r'[\\/:*?"<>|\x00-\x1f]')


def _real_date(text):
    try:
        when = datetime.strptime(text, '%Y-%m-%d')
    except ValueError:
        return False
    if when > datetime.now() + timedelta(days=366):   # 9999 年这类：文件夹排在最后，以后同名的归档都会归进去
        return False
    return bool(re.fullmatch(r'\d{4}-\d{2}-\d{2}', text))


def beijing_today():
    return datetime.now(timezone(timedelta(hours=8))).strftime('%Y-%m-%d')


def load_config(work, given):
    path = None
    if given:
        path = inside(work, given, what='配置文件', example='归档配置.json')[1]
    else:
        for n in CONFIG_NAMES:
            try:
                path = inside(work, n, what='配置文件')[1]
                break
            except Bad:
                continue
    cfg = copy.deepcopy(DEFAULT_CONFIG)
    note = '用内置目录结构'
    if path is not None:
        try:
            data = json.loads(path.read_text(encoding='utf-8-sig'))
        except (OSError, ValueError, RecursionError) as e:   # 几千层套着的也算读不出来
            raise Bad(f'配置文件 {path.name} 读不出来或不是 JSON：{e}。用 deliver archive init 重新生成一份再改。')
        if not isinstance(data, dict):
            raise Bad(f'配置文件 {path.name} 最外层要是一个对象。')
        cfg.update(data)
        note = f'用配置文件 {path.name}'
    for k in ('root', 'folder', 'final_dir', 'preview_dir', 'project_dir', 'delivery_dir', 'final_name', 'preview_name', 'record'):
        if not isinstance(cfg.get(k), str) or not cfg[k].strip():
            raise Bad(f'归档配置里的 {k} 要写一段文字，现在是 {cfg.get(k)!r}。')
    for k in ('folder', 'final_dir', 'preview_dir', 'project_dir', 'delivery_dir', 'final_name', 'preview_name', 'record'):
        if BAD_NAME.sub('', cfg[k]) != cfg[k] or cfg[k] in ('.', '..'):
            raise Bad(f'归档配置里的 {k}（{cfg[k]}）带了不能放进文件名的符号，只写一层名字，不带斜杠。')
    if not isinstance(cfg['preview_height'], int) or not 120 <= cfg['preview_height'] <= 1080:
        raise Bad(f'归档配置里的 preview_height 要写 120 到 1080 的整数，现在是 {cfg["preview_height"]!r}。')
    return cfg, note


def init_config(work, out, force):
    rel, path = out_path(work, out, '归档配置.json')
    path.parent.mkdir(parents=True, exist_ok=True)
    name = save_new(path, (json.dumps(DEFAULT_CONFIG, ensure_ascii=False, indent=2) + '\n').encode('utf-8'))
    rel = Path(rel).with_name(name).as_posix()
    return f'已生成 {rel}。改里面的文件夹名和各子文件夹名，归档时用 --config {rel} 选这份。'


KEPT_OUT = {'software': '软件程序文件夹', 'user': '软件设置和账号文件夹', 'prefs': '你的偏好文件夹', 'system': '系统文件夹', 'project': '别的项目的文件夹'}
NEVER = '这个位置属于{kind}，软件不往这里归档，这次什么都没做。换个位置再归档，选项目里的文件夹，或者用户自己的其他文件夹，比如另一块盘上放归档的文件夹。'
UNASKED = ('{where}在项目外，用户既没写进偏好文件夹的说明，也没在这次对话里给出或同意，这次什么都没做。成员先问用户一句，把完整位置写出来，'
           '用户回话同意后再运行一次同样的归档命令就能做成。用户也可以把它写进偏好文件夹的说明，以后不用再问。')
FOR_ARCHIVE = re.compile(r'归档|存档|留档|备份')   # 说到这个位置的那句（那一行）要说的是归档，「参考图在某处」不算
NOT_THERE = re.compile(r'不要|不许|不能|不准|不用|别|严禁|禁止|勿|不再|取消|除了|以外')   # 一句里带这些就不算写明或同意：「不要归档到某处」不是让归到那
YES = re.compile(r'(?:我)?(?:同意|可以|好|行|嗯+|确认|确定|没问题|就这样|就放那|放那吧|ok|okay|yes|sure)(?:的|吧|啦|了|呀|啊|呢)?[。.!！~\s]*', re.I)   # 整句就是一句同意，
# 和定时插件同一个认法：「等一下」「再说」「可以吗？」「好看」都不算


def kept_out(work):
    """项目外不许放归档的地方：（哪类，位置）。用户写了、同意了也不行。"""
    places = [('software', Path(__file__).resolve().parents[2])]
    places += [('software', Path(os.environ['CREATOR_PROGRAMS_DIR']))] if os.environ.get('CREATOR_PROGRAMS_DIR') else []
    places += [('prefs', prefs_folder())] if prefs_folder() else []   # before the user folder it sits in by default: the nearer name is said
    places += [('user', os.environ['CREATOR_USER_DIR'])] if os.environ.get('CREATOR_USER_DIR') else []
    system = [os.environ.get(k) for k in ('WINDIR', 'SystemRoot', 'ProgramFiles', 'ProgramFiles(x86)', 'ProgramW6432', 'ProgramData', 'APPDATA', 'LOCALAPPDATA')]
    system += [str(Path.home() / 'AppData')] if os.name == 'nt' else ['/etc', '/usr', '/bin', '/sbin', '/lib', '/var', '/boot', '/System', '/Library', str(Path.home() / 'Library')]
    return places + [('system', Path(p)) for p in system if p]


def prefs_folder():
    """用户的偏好文件夹（和软件、发布插件同一个算法）：用户文件夹里的 偏好文件夹.json 指到哪就是哪，没指就是用户文件夹下的「创作者偏好」。"""
    base = os.environ.get('CREATOR_USER_DIR')
    if not base:
        return None
    try:
        got = json.loads((Path(base) / '偏好文件夹.json').read_text(encoding='utf-8-sig'))
        if not _is_link(Path(base) / '偏好文件夹.json') and isinstance(got, dict) and isinstance(got.get('folder'), str) and Path(got['folder']).is_absolute():
            return Path(got['folder'])
    except (OSError, ValueError):
        pass
    return Path(base) / '创作者偏好'


def _said(path, text):
    """这段话里有没有原样写着这一整个位置（大小写、正反斜杠、末尾一个斜杠不论）：写的是「归档2」、它下面的「归档/a.png」或它上面一层，都不算。"""
    plain = lambda t: re.sub(r'/+', '/', str(t).replace('\\', '/')).casefold()
    return bool(re.search(r'(?<![\w:/.-])' + re.escape(plain(path).rstrip('/')) + r'/?(?=$|[\s，。,;；、"\'」』）)?？!！])', plain(text)))


def _for_archive(path, text):
    return any(_said(path, line) and FOR_ARCHIVE.search(line) and not NOT_THERE.search(line) for line in str(text).splitlines())


def written_or_agreed(path, ctx):
    """用户写明或同意过的归档位置：用户自己在命令行里给的；偏好文件夹里说明文件写着的；这件活的对话里用户说出的，或者用户回话同意了问它的那句里写着的。"""
    if ctx.get('seat') == 'owner':
        return True
    folder = prefs_folder()
    if folder and folder.is_dir() and not _is_link(folder) and not any((p / '.creator').is_dir() for p in (folder, *folder.parents)):   # 项目里的人写得到的不认
        for f in sorted(folder.iterdir()):
            if f.suffix.lower() in ('.md', '.txt') and f.is_file() and not _is_link(f) and f.stat().st_size < 1 << 20 and _for_archive(path, f.read_text(encoding='utf-8', errors='replace')):
                return True
    heard = ctx.get('heard')
    return any(_for_archive(path, said) or asked and _for_archive(path, asked) and YES.fullmatch(said.strip()) for said, asked in (heard() if callable(heard) else []))


def resolve_root(work, to, cfg, ctx=None):
    """归档根目录：项目里的相对路径；项目外的位置要用户写明或同意过（written_or_agreed），软件、用户文件夹、系统文件夹和别的项目一律不行。"""
    raw = to or cfg['root']
    p = Path(raw)
    root = Path(work).resolve()
    if not p.is_absolute() or (real := p.resolve()) == root or root in real.parents:
        return inside(work, os.path.relpath(real, root) if p.is_absolute() else raw, must=False, what='归档位置', example='归档')   # the real place: a
        # whole path through a junction to the project is the project
    if any((q / '.creator').is_dir() for q in (real, *real.parents)):   # the nearest name first: a project kept anywhere is a project
        raise Bad(NEVER.format(kind=KEPT_OUT['project']))
    for kind, place in kept_out(work):
        place = Path(place).resolve()
        if real == place or place in real.parents:
            raise Bad(NEVER.format(kind=KEPT_OUT[kind]))
    if not written_or_agreed(os.path.abspath(p), ctx or {}):
        raise Bad(UNASKED.format(where=os.path.abspath(p)))
    return str(p), p


def fill(template, **values):
    """只换 {date}、{title}、{version} 这几个占位词，别的花括号原样留着：不用 .format，免得配置里写 {title.__class__} 这类东西读出程序内部。"""
    for k, v in values.items():
        template = template.replace('{' + k + '}', str(v))
    return template


def owner_key(work, title, cfg):
    # 只保存摘要。目录在原路径删掉重建后，也不能把新项目当成原来的客户。
    path = Path(work).resolve()
    info = path.stat()
    identity = [os.path.normcase(str(path)), 0 if sys.platform == 'darwin' else info.st_dev, info.st_ino,   # 苹果的盘号每次开机都可能换
                getattr(info, 'st_birthtime_ns', 0),
                title, cfg['folder']]
    return hashlib.sha256(json.dumps(identity).encode()).hexdigest()


OWNER = '.归档来源'


def owned(folder, key):
    marker = folder / OWNER
    try:
        return (not _is_link(folder) and not _is_link(marker) and marker.is_file()
                and marker.stat().st_size == len(key) and marker.read_bytes() == key.encode('ascii'))
    except OSError:
        return False


def find_folder(root, title, cfg, date, key):
    """只认本项目同一标题的归档。无法确认来源的旧目录保持原样。"""
    wanted = root / fill(cfg['folder'], date=date.replace('-', ''), title=title)
    if not root.is_dir():
        return wanted
    for folder in sorted(root.iterdir(), reverse=True):
        if folder.is_dir() and owned(folder, key):
            return folder
    return next(candidates(wanted))


def claim(dest, key):
    if owned(dest, key):
        return
    try:
        dest.mkdir(parents=True)
    except FileExistsError:
        if owned(dest, key):
            return
        raise Bad('这个归档位置已被占用，原有文件没有动。请重试。') from None
    save_new(dest / OWNER, key.encode('ascii'), number=False)


def encode_preview(src, dst, height):
    """先挨个试显卡编码（N 卡、核显、A 卡），都起不来退回处理器（没有独立显卡的电脑也要出得了片），码率和显卡出的一样。核显关掉 B 帧，缘由见 clips/main.py。"""
    tries = (('h264_nvenc', ['-preset', 'p4', '-b:v', '1500k']), ('h264_qsv', ['-global_quality', '30', '-preset', 'slow', '-bf', '0']),
             ('h264_amf', ['-quality', 'balanced', '-b:v', '1500k']), ('libx264', ['-preset', 'medium', '-b:v', '1500k', '-maxrate', '2000k', '-bufsize', '3000k']))
    if sys.platform == 'darwin':   # Mac：再试系统的硬件编码 videotoolbox，试不过照旧退回处理器
        tries = tries[:3] + (('h264_videotoolbox', ['-b:v', '1500k']),) + tries[3:]
    last = ''
    for enc, extra in tries:
        cmd = ['ffmpeg', '-v', 'error', '-y', '-dts_delta_threshold', '1000000', '-i', str(src), '-vf', f'scale=-2:{height}', '-c:v', enc, *extra, '-pix_fmt', 'yuv420p',
               '-c:a', 'aac', '-b:a', '96k', '-movflags', '+faststart', str(dst)]
        done = call(cmd, timeout=ENCODE_WAIT)
        if done.returncode == 0 and Path(dst).is_file() and Path(dst).stat().st_size > 0:
            return enc
        last = f'{enc}：{tail(done.stderr)}'
        if Path(dst).exists():
            Path(dst).unlink()
    raise Bad(f'480p 转码失败，显卡编码（N 卡、核显、A 卡）和处理器都没编成（最后一次：{last}）。确认显卡驱动正常（笔记本出门可能关了独显，核显也不行就要看驱动）后重试。')


def copy_in(work, paths, folder, what):
    if not paths:
        return []
    folder.mkdir(parents=True, exist_ok=True)
    names = []
    for p in paths:
        rel, ab = inside(work, p, must=False, what=what, example='交付/文稿')
        names.append(copy_new(ab, folder / ab.name).name)
    return names


def check_paths(work, paths, what, dest):
    for p in paths:
        rel, ab = inside(work, p, must=False, what=what, example='交付/文稿')
        if ab.is_dir() and dest.is_relative_to(ab.resolve()):
            raise Bad(f'归档位置不能放在要复制的「{rel}」里，请用 --to 换个文件夹。')
        if not ab.exists():
            raise Bad(f'项目里找不到 {rel}（{what}）。确认路径写对了，没有就别写。')


def append_record(path, date, what, where):
    row = f'| {date} | {what.replace("|", "／")} | {where.replace("|", "／")} |'
    path.parent.mkdir(parents=True, exist_ok=True)
    pattern = re.compile(re.escape(path.stem) + r'(?:_(\d+))?' + re.escape(path.suffix), re.I)
    # 每次只争下一版。有人先写完时重读它，不能把旧内容直接另存到下一个编号。
    while True:
        versions = {int(m[1] or 1): p for p in path.parent.iterdir() if (m := pattern.fullmatch(p.name))}
        n = max(versions, default=0) + 1
        target = path if n == 1 else path.with_name(f'{path.stem}_{n}{path.suffix}')
        raw = HEADER.encode('utf-8')
        for _, previous in sorted(versions.items(), reverse=True):
            if not _is_link(previous) and previous.is_file():
                body = previous.read_bytes()
                if body.startswith('# 交付记录'.encode('utf-8')):
                    raw = body
                    break
        nl = b'\r\n' if b'\r\n' in raw else b'\n'
        try:
            return save_new(target, raw + (b'' if raw.endswith(b'\n') else nl) + row.encode('utf-8') + nl, number=False)
        except FileExistsError:
            if not os.path.lexists(target):
                raise


def commit_files(dest, key, files, record, date, what):
    """先备齐全部文件。旧目录只追加，若最后一步失败，只撤回本次发布的文件。"""
    made, folders, plan = [], [], []
    new = not dest.exists()
    folder = files[0][1].parent / '整份归档' if new else dest
    claim(folder, key)
    try:
        for label, source, target in files:
            target = folder / target.relative_to(dest)
            if not target.parent.exists():
                try:
                    target.parent.mkdir()
                    folders.append(target.parent)
                except FileExistsError:
                    if _is_link(target.parent) or not target.parent.is_dir():
                        raise
            stamp = source.stat()
            actual = publish(source, target)
            made.append((actual, source, stamp))
            plan.append(f'{label} {actual.parent.name}/{actual.name}')
        leftovers = [p.name for p in made[0][0].parent.iterdir() if p.is_file() and p != made[0][0]]
        name = append_record(folder / record, date, what, str(dest))
        if new:
            try:
                os.rename(folder, dest)
            except OSError:
                # 两人同时首次归档。只在胜出的是同一项目时，把暂存件按续版规则追加。
                if not owned(dest, key):
                    raise
                pending = [(label, source, target) for (label, _, target), (source, _, _) in zip(files, made)]
                return commit_files(dest, key, pending, record, date, what)
    except BaseException:
        if new:
            raise
        stuck = []
        for actual, source, stamp in reversed(made):
            try:
                if not os.path.samestat(stamp, actual.stat()):
                    stuck.append(actual.name)
                    continue
                os.rename(actual, source)
            except OSError:
                stuck.append(actual.name)
        for directory in reversed(folders):
            try:
                directory.rmdir()
            except OSError:
                pass
        if stuck:
            raise Bad('归档未完成，以下新增文件被占用，未能撤回，请勿交付：' + '、'.join(stuck)) from None
        raise
    return plan + [f'交付记录 {name}'], leftovers


def build(work, title, final, version, projects, delivers, to, config, note, date, dry, no_preview, force, ctx=None):
    if not title or BAD_NAME.search(title) or title in ('.', '..'):
        raise Bad('标题要写成一段能当文件夹名的文字，不带 \\ / : * ? " < > |，比如 第一集。')
    if date and not _real_date(date):   # 2030-13-45、9999-99-99 这类：建出的文件夹排在最后，以后同名的归档都会归进去
        raise Bad(f'--date 写成 2030-01-01 这样，你写的是 {date!r}。')
    if version and BAD_NAME.search(version):
        raise Bad('--version 只写一小段，比如 v2，不带斜杠。')
    cfg, cnote = load_config(work, config)
    date = date or beijing_today()
    version = version or 'v1'
    frel, fabs = inside(work, final, what='定稿成片', example='导出/成片_1080p.mp4')
    if fabs.suffix.lower() not in VIDEO_EXTS:
        raise Bad(f'定稿成片 {frel} 不是视频文件。归档的是成片；工程和交付文件用 --project、--deliver 带上。')
    root_label, root = resolve_root(work, to, cfg, ctx)
    key = owner_key(work, title, cfg)
    dest = find_folder(root, title, cfg, date, key)
    check_paths(work, projects, '工程文件', dest.resolve())
    check_paths(work, delivers, '交付文件', dest.resolve())
    info = probe_video(fabs)
    from . import masked
    picked, _, names = masked.safe(work, fabs, 0, info.get('duration') or None, '归档', Bad)
    if picked != frel:
        raise Bad(f'定稿缺少遮挡 {"、".join(names)}，请核对 {picked} 再归档。')
    final_dst = dest / cfg['final_dir'] / (fill(cfg['final_name'], title=title, version=version) + fabs.suffix.lower())
    prev_dst = dest / cfg['preview_dir'] / (fill(cfg['preview_name'], title=title, version=version) + '.mp4')
    head = f'归档到 {dest.name}（{cnote}）'
    if dry:
        return (f'{head}。只看计划，没动任何文件：成片 {cfg["final_dir"]}/{final_dst.name}。'
                + (f'480p {cfg["preview_dir"]}/{prev_dst.name}。' if not no_preview else '')
                + f'工程文件 {len(projects)} 份，交付文件 {len(delivers)} 份。重名时自动编号。')
    if any(_is_link(p) for p in (dest, final_dst.parent, prev_dst.parent, dest / cfg['project_dir'], dest / cfg['delivery_dir'])):
        raise Bad('归档里有链接或目录联接，换一个真实文件夹。')
    what = f'{version} 定稿成片 1080p' + (' 和 480p' if not no_preview else '') + (f'，工程 {len(projects)} 份' if projects else '') + (f'，交付文件 {len(delivers)} 份' if delivers else '') + (f'（{note}）' if note else '')
    enc = ''
    root.mkdir(parents=True, exist_ok=True)
    with TempFolder(dir=root, prefix='.归档准备-') as tmp:
        stage = Path(tmp)
        final_file = stage / ('final' + fabs.suffix)
        shutil.copy2(fabs, final_file)
        files = [('成片', final_file, final_dst)]
        if not no_preview:
            preview = stage / 'preview.mp4'
            enc = encode_preview(final_file, preview, cfg['preview_height'])
            files.append(('480p', preview, prev_dst))
        for items, field, label in ((projects, 'project_dir', '工程文件'), (delivers, 'delivery_dir', '交付文件')):
            for name in copy_in(work, items, stage / field, label):
                files.append((label, stage / field / name, dest / cfg[field] / name))
        plan, leftovers = commit_files(dest, key, files, cfg['record'], date, what)
    text = f'{head}，已完成：\n- ' + '\n- '.join(plan) + f'\n交付记录里追加了：{date}，{what}。'
    if enc:
        text += f'480p 用 {enc} 转出。'
    if enc == 'libx264':   # 显卡编码都起不来，退回了处理器（没有独立显卡也要出得了片）
        secs = float(info.get('duration') or 0) * 30 * (854 * 480) / (1920 * 1080) / 25
        text += f'这台电脑没有可用的显卡编码，改用处理器出片，会慢一些（这样长的一段大约要{"不到半分钟" if secs < 30 else f"约 {max(1, round(secs / 60))} 分钟"}）。'
    if info['height'] != 1080:
        text += f'\n注意：这份成片高度是 {info["height"]}，不是 1080。1080p 那一份请确认拿对了文件。'
    if leftovers:
        text += f'\n注意：成片文件夹里还有别的文件 {"、".join(leftovers[:5])}，我没删。「只留一份」要你确认后自己清掉。'
    return text
